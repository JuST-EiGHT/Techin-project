"""Тестовый магазин для проверки в браузере и замеров (skill verify): пользователь t1@example.com / password123,
40 товаров с длинными названиями, цены, остатки на 4 кластерах, начисления Ozon API за 120 дней (2–7 продаж в день,
привязаны к товарам), таблица продаж; заказы (отправления FBO за 90 дней, шаг 10.8a): каждая продажа — доставленный заказ
за 1–5 дней до начисления, ~12 % заказов отменены (треть — после отправки), заказы последних 3 дней ещё едут, ~3 % покупок
вернули («Возврат выручки» по номеру отправления). Только для локальной базы ozon_e2e — не для сервера.

    cd backend && PYTHONPATH=. python ../.claude/skills/verify/seed.py
"""
import asyncio
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
from sqlalchemy import delete, select

from app.db.session import AsyncSessionLocal
from app.models.api_credential import ApiCredential
from app.models.accrual import Accrual, AccrualDay
from app.models.customer_price import CustomerPrice
from app.models.posting import FBO, Posting, PostingItem, PostingSync
from app.models.product import Product, ProductPrice
from app.models.promotion import Promotion, PromotionProduct
from app.models.user import User
from app.models.warehouse import ProductStock, Warehouse
from app.services import sales
from app.services.encryption import encrypt

EMAIL, PASSWORD = "t1@example.com", "password123"
NAMES = ["Подшипник шариковый радиальный однорядный 6204 2RS C3 20x47x14 NACHI Таиланд", "Подшипник 6201 12x32x10 NACHI",
         "Подшипник кондиционера автомобильного компрессора ACB355222 NACHI Япония оригинал", "Подшипник 6000 2RS 10x26x8"]
CLUSTERS = [("Казань", "КАЗАНЬ_РФЦ"), ("Ростов", "РОСТОВ_РФЦ"), ("Москва, МО и Дальние регионы", "ХОРУГВИНО_РФЦ"),
            ("Красноярск", "КРАСНОЯРСК_РФЦ")]


async def main() -> None:
    # пользователь — через API (регистрация открыта: REGISTRATION_MODE=open), уже есть — не страшно
    httpx.post("http://localhost:8000/api/v1/auth/register", json={"email": EMAIL, "password": PASSWORD, "full_name": "Тест"})
    random.seed(7)
    now, today = datetime.now(timezone.utc), date.today()
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
        if (await db.execute(select(Product.id).where(Product.user_id == user.id).limit(1))).first():
            print("товары уже есть — пропускаю")
            return
        whs = []
        for i, (cluster, name) in enumerate(CLUSTERS):
            w = Warehouse(user_id=user.id, ozon_warehouse_id=1000 + i, name=name, type="FBO", cluster_id=10 + i,
                          cluster_name=cluster, macrolocal_cluster_id=10 + i, synced_at=now)
            db.add(w)
            whs.append(w)
        products = []
        for n in range(40):
            p = Product(user_id=user.id, ozon_product_id=500000 + n, ozon_sku=3145300000 + n,
                        offer_id=f"{6200 + n}-2RS.C3.SRL.NAC.TH" if n % 3 else f"ACB{355200 + n}.NAC.JP",
                        name=NAMES[n % len(NAMES)] + (f" вариант {n}" if n >= 4 else ""), barcode=f"46000000{n:05d}",
                        vat=Decimal("0.22"), synced_at=now)
            db.add(p)
            await db.flush()
            products.append(p)
            price = Decimal(random.randint(400, 4000))
            db.add(ProductPrice(product_id=p.id, snapshot_at=now - timedelta(days=60), price=price, min_price=price * Decimal("0.8"),
                                old_price=price * 2, marketing_price=price * Decimal("0.95"), commission_pct=Decimal("19.5"),
                                price_index=random.choice(["GREEN", "YELLOW", "RED", None])))
            # цена для покупателя (шаг 4.3b): у каждого пятого — нет данных; у второго — выше вашей; у третьего — пропуск
            if n % 5:
                for k, ago in enumerate((40, 26, 12, 3)):
                    value = price * Decimal(random.randint(40, 70)) / 100 if n != 1 else price * Decimal("1.05")
                    db.add(CustomerPrice(product_id=p.id, snapshot_at=now - timedelta(days=ago, hours=k),
                                         customer_price=None if (n == 2 and ago == 12) else value.quantize(Decimal("0.01")),
                                         currency="RUB", price_limit=price, raw={}))
            for w in whs:
                if random.random() < 0.7:
                    db.add(ProductStock(product_id=p.id, warehouse_id=w.id, snapshot_at=now, present=random.randint(0, 120),
                                        reserved=None, in_transit=random.choice([0, 0, 5, 12])))
        promo = Promotion(user_id=user.id, ozon_action_id=7001, title="Распродажа недели", action_type="DISCOUNT",
                          date_from=now - timedelta(days=3), date_to=now + timedelta(days=4), is_participating=True,
                          synced_at=now)
        db.add(promo)
        await db.flush()
        for n, p in enumerate(products[:8]):  # 4 участвуют, 4 можно добавить
            db.add(PromotionProduct(promotion_id=promo.id, product_id=p.id, is_active=n < 4, first_seen_at=now, synced_at=now,
                                    action_price=Decimal(300 + 50 * n), max_action_price=Decimal(320 + 50 * n)))
        await db.execute(delete(Accrual).where(Accrual.user_id == user.id))
        orders: list[tuple[date, Product, str, Decimal, str]] = []  # день заказа, товар, номер, цена, статус
        for d in range(120):
            day, k = today - timedelta(days=d + 1), 0
            for _ in range(random.randint(2, 7)):
                p = random.choice(products)
                post, price = f"{random.randint(10**7, 10**8)}-0001-1", Decimal(random.randint(500, 3500))
                for t, amount, qty in (("Выручка", price, 1), ("Вознаграждение за продажу", -price * Decimal("0.19"), None),
                                       ("Логистика", Decimal(-random.randint(60, 140)), None), ("Последняя миля", Decimal(-25), None)):
                    k += 1
                    db.add(Accrual(user_id=user.id, product_id=p.id, posting_number=post, sku=p.ozon_sku, type_name=t,
                                   accrual_date=day, amount=amount, quantity=qty, source="api", sync_scope=f"day:{day}",
                                   line_no=k, raw_json={"operation": "x" * 1500}))
                orders.append((day - timedelta(days=random.randint(1, 5)), p, post, price, "delivered"))
                if random.random() < 0.03:  # покупку вернули через несколько дней
                    back = min(day + timedelta(days=random.randint(2, 8)), today - timedelta(days=1))
                    for kind, amount, qty in (("Возврат выручки", -price, -1), ("Обратная логистика", Decimal(-50), 1)):
                        k += 1
                        db.add(Accrual(user_id=user.id, product_id=p.id, posting_number=post, sku=p.ozon_sku,
                                       type_name=kind, accrual_date=back, amount=amount, quantity=qty, source="api",
                                       sync_scope=f"ret:{post}", line_no=k))
            k += 1
            db.add(Accrual(user_id=user.id, type_name="Размещение товаров на складах", accrual_date=day, amount=Decimal(-40),
                           source="api", sync_scope=f"day:{day}", line_no=k))
            db.add(AccrualDay(user_id=user.id, day=day, synced_at=now, entries=k))
        for d in range(90):  # отмены и заказы, которые ещё едут
            day = today - timedelta(days=d)
            for _ in range(random.randint(0, 2) if d > 2 else random.randint(2, 5)):
                p = random.choice(products)
                status = "cancelled" if d > 2 or random.random() < 0.2 else "delivering"
                orders.append((day, p, f"{random.randint(10**7, 10**8)}-0002-1", Decimal(random.randint(500, 3500)), status))
        start = today - timedelta(days=90)
        for i, (day, p, number, price, status) in enumerate(orders):
            if day < start:
                continue
            post = Posting(user_id=user.id, scheme=FBO, posting_number=number, status=status, day=day, synced_at=now,
                           ordered_at=datetime(day.year, day.month, day.day, 9, tzinfo=timezone.utc),
                           raw_json={"cancellation": {"cancelled_after_ship": status == "cancelled" and i % 3 == 0}})
            post.items = [PostingItem(sku=p.ozon_sku, offer_id=p.offer_id, product_id=p.id, quantity=1, price=price)]
            db.add(post)
        db.add(PostingSync(user_id=user.id, scheme=FBO, loaded_from=start, synced_at=now))
        # ненастоящий ключ Ozon: главная и разделы показывают данные, как у магазина с ключом (в Ozon не ходим —
        # синхронизация с ним упадёт с ошибкой ключа, проверкам интерфейса это не мешает)
        db.add(ApiCredential(user_id=user.id, label="Тестовый ключ", client_id="000000", api_key_encrypted=encrypt("test"),
                             is_active=True, expires_at=now + timedelta(days=90)))
        await db.commit()
        await sales.rebuild_all(db, user.id)
        await db.commit()
    print("готово: 40 товаров, начисления за 120 дней, заказы за 90 дней, цены для покупателя, акция")


asyncio.run(main())

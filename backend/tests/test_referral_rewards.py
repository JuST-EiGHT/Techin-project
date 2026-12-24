"""Реферальная программа, шаги 11.8–11.9 (и разбор отчётов «Внешний трафик» — 11.3 в составе 11.8).

Сценарий владельца: участник с личной ссылкой → загружен отчёт Ozon «по заказам» (номер заказа частично скрыт) → заказ
друга найден в отправлениях и начислениях магазина → засчитан только выкупленный и не возвращённый → положен промокод →
акция «Скидка по промокоду» в Ozon (предпросмотр → подтверждение → журнал, только товары без минуса) → коды из файла
Ozon → код выдан участнику → отмечен отправленным. Отчёты — копии образцов владельца (заголовки как есть, данные условные)."""
import io
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
import respx
from openpyxl import Workbook
from sqlalchemy import select

from app.core.config import settings
from app.engine import referral_orders as ro
from app.engine import referral_rewards as rw
from app.integrations.xlsx import traffic as parser
from app.models.accrual import Accrual
from app.models.audit import AuditLog
from app.models.posting import Posting, PostingItem
from app.models.product import Product
from app.services.sync.finance import today_msk
from tests.test_discounts import OFFER
from tests.test_pricing import add_sales
from tests.test_sync_promotions import auth, setup_user

API = "/api/v1/referral"
PREFIX = "vendor_org_123456"
SUM = "для расчёта берём предельную цену"
DETAIL_HEAD = ["Дата заказа", "ID категории", "Категория", "SKU / Название товара", "Seller ID", "Продавец", "Brand ID",
               "Бренд", "Source/Medium", "Campaign", "Content", "Term", "Заказано товаров, шт.",
               f"Заказано на сумму, {SUM} без акций, руб.", f"Заказано на сумму, {SUM}, руб.", "Тип заказа",
               "Номер заказа"]
PRODUCTS_HEAD = ["Дата заказа", "ID категории", "Категория", "SKU / Название товара", "Seller ID", "Продавец", "Brand ID",
                 "Бренд", "Source/Medium", "Campaign", "Content", "Term", "Заказано товаров в рамках сессии, шт.",
                 f"Заказано на сумму в рамках сессии, {SUM} без акций, руб.",
                 f"Заказано на сумму в рамках сессии, {SUM}, руб.", "Заказано товаров в рамках окна атрибуции, шт.",
                 f"Заказано на сумму в рамках окна атрибуции, {SUM} без акций, руб.",
                 f"Заказано на сумму в рамках окна атрибуции, {SUM}, руб."]
SOURCES_HEAD = ["Дата", "Source/Medium", "Campaign", "Content", "Term", "Тип продвигаемой страницы", "Сессии",
                "Посещения карточки товара", "Добавления в корзину", "Добавления в избранное",
                "Сессии без взаимодействий", "Средняя длительность сессии чч:мм:сс",
                "Заказано товаров в рамках сессии, шт.", f"Заказано на сумму в рамках сессии, {SUM}, руб.",
                f"Заказано на сумму в рамках сессии, {SUM} без акций, руб.",
                "Заказано товаров в рамках окна атрибуции, шт.", f"Заказано на сумму в рамках окна атрибуции, {SUM}, руб.",
                f"Заказано на сумму в рамках окна атрибуции, {SUM} без акций, руб."]


def xlsx(sheets: dict[str, list[list]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def detail_row(day: str, sku: int, content: str, number: str, kind: str = "В рамках окна атрибуции", qty: int = 1,
               amount: int = 1630):
    return [day, 383676, "Подшипники", f"{sku}/Подшипник {sku}", 2626, "Магазин", 1013, "Бренд", "referral/friend",
            f"{PREFIX}_friends", content, "", qty, 4000, amount, kind, number]


def orders_file(rows: list[list], products: list[list] | None = None) -> bytes:
    return xlsx({"Отчет по товарам": [PRODUCTS_HEAD, *(products or [])], "Детализация по заказам": [DETAIL_HEAD, *rows]})


# ── разбор (11.3 в составе 11.8) ──


def test_parse_orders_both_sheets_and_names():
    content = orders_file([detail_row("2026-03-29", 1234567890, "ref_abc234", "****4821-0137"),
                           detail_row("2026-04-22", 1234567890, "", "****7310-0002", kind="В рамках сессии")])
    r = parser.parse(content, "vendor_1_campaigns_orders_01.01.2026-28.11.2026.xlsx")
    assert (r.kind, r.has_detail, r.period_start, r.period_end) == ("orders", True, date(2026, 1, 1), date(2026, 11, 28))
    a, b = r.orders
    assert (a.sku, a.product_name, a.source, a.medium, a.content) == (1234567890, "Подшипник 1234567890", "referral",
                                                                      "friend", "ref_abc234")
    assert (a.kind, b.kind, a.amount, a.amount_no_promo, a.order_number) == (
        "window", "session", Decimal(1630), Decimal(4000), "****4821-0137")


def test_parse_products_sheet_only_and_sources():
    """Без «Детализации» — итоги по товару, в сессии и в окне отдельно, без номеров; «по источникам» — сессии и время."""
    prod = ["2026-10-06", 1, "К", "1234500001/Массажёр", 2, "М", 3, "Б", "site/banner", "c", "ref_xyz", "", 1, 900, 800,
            2, 2400, 2000]
    r = parser.parse(xlsx({"Отчет по товарам": [PRODUCTS_HEAD, prod]}), "x_orders_10.11.2026-10.11.2026.xlsx")
    assert not r.has_detail and [(o.kind, o.qty, o.amount, o.order_number) for o in r.orders] == [
        ("session", 1, Decimal(800), None), ("window", 2, Decimal(2000), None)]
    empty = parser.parse(xlsx({"Отчет по товарам": [PRODUCTS_HEAD]}), "x_orders_10.11.2026-10.11.2026.xlsx")
    assert (empty.kind, empty.orders, empty.period_start) == ("orders", [], date(2026, 11, 10))
    src = ["2026-11-12", "inst/description", "c", "ref_xyz", "", "Страница продавца", 3, 2, 1, 0, 1, "00:01:05",
           0, 0, 0, 1, 1630, 4000]
    s = parser.parse(xlsx({"Отчет по каналам": [SOURCES_HEAD, src, ["нет даты"] + [""] * 17]}), "без периода.xlsx")
    assert s.kind == "sources" and s.sources[0].sessions == 3 and s.sources[0].duration_s == 65
    assert s.sources[0].window_sum == Decimal(1630) and s.sources[0].window_sum_no_promo == Decimal(4000)
    assert s.period_start == s.period_end == date(2026, 11, 12)  # нет периода в имени — по строкам
    assert "Строка 3" in s.warnings[0]


def test_parse_rejects_other_files():
    with pytest.raises(Exception, match="не отчёт Ozon «Внешний трафик»"):
        parser.parse(xlsx({"Лист1": [["Тип начисления", "Сумма итого, руб."]]}), "x.xlsx")


# ── выкуп по скрытому номеру (11.8) ──


def test_masked_number_matching():
    assert ro.masked_key("****4821-0137") == ("4821", "0137") and ro.masked_key("") is None
    assert ro.order_of("12344821-0137-1") == "12344821-0137"
    c = lambda num, **kw: ro.Candidate(num, skus={5}, day=date(2026, 3, 29), **kw)
    bought = ro.verdict("****4821-0137", 5, date(2026, 3, 29), [c("12344821-0137", revenue={5})])
    assert (bought.status, bought.order_number) == (ro.BOUGHT, "12344821-0137")
    assert ro.verdict("****4821-0137", 5, date(2026, 3, 29), [c("12344821-0137", revenue={5}, returned={5})]).status \
        == ro.RETURNED
    assert ro.verdict("****4821-0137", 5, date(2026, 3, 29), [c("12344821-0137", status="cancelled")]).status == ro.CANCELLED
    assert ro.verdict("****4821-0137", 5, date(2026, 3, 29), [c("12344821-0137", status="delivering")]).status == ro.WAITING
    assert ro.verdict("****4821-0137", 5, date(2026, 3, 29), [c("99994821-0138")]).status == ro.NOT_FOUND
    assert ro.verdict(None, 5, date(2026, 3, 29), []).status == ro.NO_NUMBER
    two = [c("11114821-0137"), c("22224821-0137")]
    assert ro.verdict("****4821-0137", 5, date(2026, 3, 29), two).status == ro.AMBIGUOUS
    two[1].day = date(2026, 1, 1)  # день помогает
    assert ro.verdict("****4821-0137", 5, date(2026, 3, 29), two).order_number == "11114821-0137"


def test_reward_rules_and_prices():
    assert rw.earned(5, 2) == 2 and rw.earned(1, 3) == 0
    assert rw.discounted(Decimal(540), Decimal(10)) == Decimal("486.00")
    assert rw.max_safe_percent(Decimal(500), Decimal(400)) == Decimal("20.0")
    assert rw.check_product(Decimal(540), Decimal(-3), [], Decimal(0)).reason.endswith("в минус")
    assert rw.check_product(Decimal(540), Decimal(30), [], Decimal(50)).ok is False
    assert rw.check_product(Decimal(540), None, ["Нет себестоимости"], Decimal(0)).reason.startswith("Прибыль не посчитать")
    assert rw.default_budget(Decimal(10), [Decimal(540), Decimal(300)], 20) == 1080
    with pytest.raises(rw.RewardError):
        rw.check_action(Decimal(95), date(2026, 12, 1), date(2026, 12, 31), 10, date(2026, 11, 28))
    with pytest.raises(rw.RewardError, match="позже начала"):
        rw.check_action(Decimal(10), date(2026, 12, 1), date(2026, 12, 1), 10, date(2026, 11, 28))


def test_rubles_to_percent():
    """Ozon с 17.11.2026 — только проценты: желаемые рубли → целый процент по медиане цен."""
    prices = [Decimal(500), Decimal(1000), Decimal(20000)]
    r = rw.percent_for(Decimal(50), prices)
    assert (r.percent, r.typical_price, r.typical_off) == (Decimal(5), Decimal(1000), Decimal(50))
    assert (r.min_off, r.max_off) == (Decimal(25), Decimal(1000))
    assert rw.percent_for(Decimal(1), prices).percent == 1  # не ноль
    assert rw.percent_for(Decimal(50), [Decimal(540), Decimal(0)]).percent == 9
    for amount in (10, 37, 120, 333, 900):  # у обычного товара — с точностью до половины процента
        r = rw.percent_for(Decimal(amount), prices)
        assert r.percent == int(r.percent) and abs(r.typical_off - amount) <= r.typical_price / 200
    with pytest.raises(rw.RewardError, match="90 %"):
        rw.percent_for(Decimal(950), prices)
    with pytest.raises(rw.RewardError, match="Нет цен"):
        rw.percent_for(Decimal(50), [])


# ── сценарий целиком ──


async def ready(client, tokens, sessions) -> tuple[uuid.UUID, dict]:
    """Магазин: товары 1001–1003 по 540 ₽, у 1001 и 1003 — себестоимость и продажа (логистика 30 ₽); префикс; участник с
    личной ссылкой на 1001."""
    me = (await client.get("/api/v1/auth/me", headers=auth(tokens))).json()
    store = await setup_user(sessions, uuid.UUID(me["id"]))
    for pid in (1001, 1003):
        await client.put(f"/api/v1/costs/{OFFER[pid]}", json={"cost_price": "164", "vat_multiplier": "1.22"},
                         headers=auth(tokens))
    await client.put("/api/v1/traffic/settings", json={"utm_prefix": PREFIX}, headers=auth(tokens))
    async with sessions() as db:
        prods = {p.ozon_product_id: p for p in (await db.scalars(select(Product).where(Product.user_id == store))).all()}
        for pid in (1001, 1003):  # продажа с логистикой 30 ₽ — без неё прибыль не посчитать
            await add_sales(db, store, prods[pid], today_msk() - timedelta(days=1), logistics=Decimal(30))
        await db.commit()
        prod = prods[1001]
    anna = (await client.post(f"{API}/participants", json={"name": "Анна", "product_id": str(prod.id)},
                              headers=auth(tokens))).json()
    return store, anna


async def add_order(sessions, store, number: str, sku: int, day: date, status: str, *, revenue=False, returned=False):
    async with sessions() as db:
        now = datetime.now(UTC)
        p = Posting(user_id=store, scheme="FBO", posting_number=f"{number}-1", order_number=number, status=status,
                    ordered_at=now, day=day, synced_at=now)
        db.add(p)
        await db.flush()
        db.add(PostingItem(posting_id=p.id, sku=sku, quantity=1))
        for n, (flag, name, amount) in enumerate(((revenue, "Выручка", 540), (returned, "Возврат выручки", -540)), 1):
            if flag:
                db.add(Accrual(user_id=store, posting_number=f"{number}-1", sku=sku, type_name=name, accrual_date=day,
                               amount=Decimal(amount), quantity=1, source="api", sync_scope=f"t:{number}", line_no=n))
        await db.commit()


async def upload(client, tokens, content: bytes, name: str):
    return await client.post("/api/v1/traffic/reports", files={"file": (name, content, "application/octet-stream")},
                             headers=auth(tokens))


async def test_purchases_counted_only_when_bought(client, tokens, sessions):
    store, anna = await ready(client, tokens, sessions)
    code, sku = anna["code"], 900001001
    d = date(2026, 3, 29)
    await add_order(sessions, store, "11114821-0137", sku, d, "delivered", revenue=True)  # выкуплен
    await add_order(sessions, store, "11113333-0001", sku, d, "delivered", revenue=True, returned=True)  # вернули
    await add_order(sessions, store, "11114444-0002", sku, d, "cancelled")  # отменён
    await add_order(sessions, store, "11115555-0003", sku, d, "delivering")  # в пути
    rows = [detail_row("2026-03-29", sku, f"ref_{code}", "****4821-0137"),
            detail_row("2026-03-29", sku, f"ref_{code}", "****3333-0001"),
            detail_row("2026-03-29", sku, f"ref_{code}", "****4444-0002"),
            detail_row("2026-03-29", sku, f"ref_{code}", "****5555-0003"),
            detail_row("2026-03-29", sku, f"ref_{code}", "****9999-0009"),  # нет в данных
            detail_row("2026-03-29", sku, "link_in_bio", "****4821-0137")]  # не участника
    name = "vendor_1_campaigns_orders_01.03.2026-31.03.2026.xlsx"
    # один и тот же файл: openpyxl пишет в книгу время сохранения — две сборки на границе секунды дают разные байты
    content = orders_file(rows)
    r = await upload(client, tokens, content, name)
    assert r.status_code == 201, r.text
    assert r.json()["report"]["kind"] == "orders" and r.json()["report"]["rows_count"] == 6
    again = await upload(client, tokens, content, name)
    assert again.json()["duplicate"] is True and "уже загружен" in again.json()["message"]  # тот же файл — без дубля

    p = (await client.get(f"{API}/participants", headers=auth(tokens))).json()
    st = p["items"][0]["stats"]
    assert (st["orders"], st["bought"], st["returned"], st["waiting"], st["unverified"]) == (5, 1, 1, 1, 1)
    assert Decimal(st["bought_sum"]) == Decimal(1630) and st["sessions"] is None  # отчёта по источникам нет — не 0
    assert p["counts"]["bought"] == 1 and p["counts"]["reward"] == 1  # правило по умолчанию: за каждую выкупленную
    assert p["items"][0]["rewards"] == {"earned": 1, "issued": 0, "available": 1, "codes": []}

    pur = (await client.get(f"{API}/purchases", headers=auth(tokens))).json()
    assert pur["total"] == 5 and pur["counts"]["bought"] == 1 and pur["counts"]["cancelled"] == 1
    bought = next(i for i in pur["items"] if i["status"] == "bought")
    assert (bought["found_order"], bought["participant_name"], bought["status_title"]) == ("11114821-0137", "Анна",
                                                                                           "Выкуплен")
    assert bought["product_id"] is not None

    # новый отчёт за те же дни заменяет старый в расчётах: там заказ уже вернули — и только один
    newer = orders_file([detail_row("2026-03-29", sku, f"ref_{code}", "****3333-0001")])
    await upload(client, tokens, newer, "vendor_1_campaigns_orders_29.03.2026-29.03.2026.xlsx")
    assert (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]["stats"]["orders"] == 1
    reports = (await client.get("/api/v1/traffic/reports", headers=auth(tokens))).json()
    await client.delete(f"/api/v1/traffic/reports/{reports[0]['id']}", headers=auth(tokens))  # скрыли новый
    assert (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]["stats"]["orders"] == 5

    # переходы — из отчёта «по источникам трафика»
    src = ["2026-03-29", "referral/friend", f"{PREFIX}_friends", f"ref_{code}", "", "Карточка товара", 7, 5, 1, 0, 2,
           "00:01:00", 0, 0, 0, 1, 1630, 4000]
    await upload(client, tokens, xlsx({"Отчет по каналам": [SOURCES_HEAD, src]}),
                 "vendor_1_campaigns_traffic_01.03.2026-31.03.2026.xlsx")
    assert (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]["stats"]["sessions"] == 7
    bad = await upload(client, tokens, xlsx({"Лист": [["что-то"]]}), "x.xlsx")
    assert bad.status_code == 400 and "Внешний трафик" in bad.json()["detail"]


@pytest.fixture
def ozon():
    with respx.mock(base_url=settings.OZON_API_URL, assert_all_called=False) as mock:
        yield mock


async def test_promo_action_preview_apply_codes_and_reward(client, tokens, sessions, ozon):
    store, anna = await ready(client, tokens, sessions)
    sku = 900001001
    await add_order(sessions, store, "11114821-0137", sku, date(2026, 3, 29), "delivered", revenue=True)
    await upload(client, tokens, orders_file([detail_row("2026-03-29", sku, f"ref_{anna['code']}", "****4821-0137")]),
                 "vendor_1_campaigns_orders_01.03.2026-31.03.2026.xlsx")

    # правило: за каждые 2 выкупленные — тогда награда ещё не положена
    r = await client.put(f"{API}/reward-rule", json={"every": 2, "type": "percent", "value": "10"}, headers=auth(tokens))
    assert r.status_code == 200 and r.json()["every"] == 2
    assert (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]["rewards"]["earned"] == 0
    await client.put(f"{API}/reward-rule", json={"every": 1, "type": "percent", "value": "10"}, headers=auth(tokens))

    # скидка, при которой всё в минус, — акцию не создать
    r = await client.post(f"{API}/actions/preview", json={"discount_type": "percent", "discount_value": "70",
                                                         "count_codes": 5}, headers=auth(tokens))
    assert r.status_code == 400 and "Ни один товар не проходит" in r.json()["detail"]
    r = await client.post(f"{API}/actions/preview", json={"discount_type": "percent", "discount_value": "10",
                                                         "count_codes": 5}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    pv = r.json()
    assert {x["offer_id"] for x in pv["products"]} == {OFFER[1001], OFFER[1003]}
    assert all(Decimal(x["unit_profit"]) >= 0 and Decimal(x["discounted"]) == Decimal("486.00") for x in pv["products"])
    assert pv["blocked"][0]["offer_id"] == "ACB305523.NAC.JP" and "себестоимост" in pv["blocked"][0]["reason"].lower()
    body = pv["ozon_request"]
    assert body["discount_type"] == "PERCENT" and body["voucher_parameters"] == {"count_codes": 5, "is_private": True,
                                                                                  "type": "ONE"}
    assert body["date_start"].startswith(str(today_msk())) and body["budget"] == 270  # 540 × 10 % × 5

    r = await client.post(f"{API}/actions/{pv['id']}/apply", json={"confirmed": False}, headers=auth(tokens))
    assert r.status_code == 400 and "Подтвердите" in r.json()["detail"]

    created = ozon.post("/v1/seller-actions/create/voucher").respond(200, json={"action_id": 777})
    added = ozon.post("/v1/seller-actions/products/add").respond(200, json={})
    ozon.post("/v1/seller-actions/voucher/get").respond(200, json={"file": "https://cdn1.ozone.ru/codes/777.csv"})
    with respx.mock(assert_all_called=False) as files:
        files.get("https://cdn1.ozone.ru/codes/777.csv").respond(200, content="Промокод;Статус\nAAA111;new\nBBB222;new\n"
                                                                 .encode("utf-8-sig"))
        files.route(host="ozon.test").pass_through()
        r = await client.post(f"{API}/actions/{pv['id']}/apply", json={"confirmed": True}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    act = r.json()
    assert (act["status"], act["ozon_action_id"], act["codes"], act["free"], act["products"]) == (
        "applied", 777, 2, 2, 2)
    sent = json.loads(created.calls[0].request.content)
    assert sent["title"].startswith("Промокоды за друзей") and sent["discount_value"] == 10.0
    prods = json.loads(added.calls[0].request.content)
    assert prods["action_id"] == 777 and {p["product_id"] for p in prods["products"]} == {1001, 1003}
    assert all(p["discount_percent"] == 10.0 for p in prods["products"])
    again = await client.post(f"{API}/actions/{pv['id']}/apply", json={"confirmed": True}, headers=auth(tokens))
    assert again.status_code == 409  # один предпросмотр — одна попытка
    async with sessions() as db:
        log = (await db.scalars(select(AuditLog).where(AuditLog.entity_type == "referral_action"))).all()
        assert [x.status for x in log] == ["applied"] and log[0].ozon_request["body"]["voucher_parameters"]

    # выдача: положено 1 — выдаём AAA111, второй раз — нельзя
    r = await client.post(f"{API}/participants/{anna['id']}/reward", headers=auth(tokens))
    assert r.status_code == 200, r.text
    code = r.json()
    assert code["code"] == "AAA111" and code["discount"] == "10 %"
    r = await client.post(f"{API}/participants/{anna['id']}/reward", headers=auth(tokens))
    assert r.status_code == 400 and "не положена" in r.json()["detail"]
    r = await client.post(f"{API}/rewards/{code['id']}/sent", json={"channel": "ozon_chat"}, headers=auth(tokens))
    assert r.status_code == 204
    pt = (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]
    assert pt["rewards"]["issued"] == 1 and pt["rewards"]["available"] == 0
    assert pt["rewards"]["codes"][0]["sent_channel"] == "Чат Ozon"
    assert (await client.get(f"{API}/actions", headers=auth(tokens))).json()[0]["free"] == 1
    titles = [e["title"] for e in (await client.get(f"{API}/participants/{anna['id']}/events", headers=auth(tokens))).json()]
    assert titles[:2] == ["Промокод отправлен", "Выдан промокод"]


async def test_ozon_errors_and_timeout(client, tokens, sessions, ozon):
    await ready(client, tokens, sessions)
    body = {"discount_type": "percent", "discount_value": "9", "count_codes": 3}
    pv = (await client.post(f"{API}/actions/preview", json=body, headers=auth(tokens))).json()
    ozon.post("/v1/seller-actions/create/voucher").respond(400, json={"message": "budget is too small"})
    act = (await client.post(f"{API}/actions/{pv['id']}/apply", json={"confirmed": True}, headers=auth(tokens))).json()
    assert act["status"] == "failed" and "budget is too small" in act["error"]

    pv2 = (await client.post(f"{API}/actions/preview", json=body, headers=auth(tokens))).json()
    ozon.post("/v1/seller-actions/create/voucher").mock(side_effect=httpx.ReadTimeout("t"))
    act2 = (await client.post(f"{API}/actions/{pv2['id']}/apply", json={"confirmed": True}, headers=auth(tokens))).json()
    assert act2["status"] == "unknown" and "могла создаться" in act2["error"]

    pv3 = (await client.post(f"{API}/actions/preview", json=body, headers=auth(tokens))).json()
    async with sessions() as db:  # предпросмотр живёт 15 минут
        from app.models.referral import ReferralAction
        row = await db.get(ReferralAction, uuid.UUID(pv3["id"]))
        row.created_at = datetime.now(UTC) - timedelta(minutes=16)
        await db.commit()
    r = await client.post(f"{API}/actions/{pv3['id']}/apply", json={"confirmed": True}, headers=auth(tokens))
    assert r.status_code == 410

    anna = (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]
    r = await client.post(f"{API}/participants/{anna['id']}/reward", headers=auth(tokens))
    assert r.status_code == 400 and "не положена" in r.json()["detail"]


async def test_rubles_become_percent(client, tokens, sessions, ozon):
    """Владелец вводит 50 ₽ (товары по 540 ₽): сервис показывает 9 %, сохраняет и отправляет в Ozon только процент."""
    store, _ = await ready(client, tokens, sessions)
    r = await client.get(f"{API}/reward-percent", params={"amount": "50"}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    assert Decimal(r.json()["percent"]) == 9 and Decimal(r.json()["typical_off"]) == Decimal("48.60")
    r = await client.get(f"{API}/reward-percent", params={"amount": "530"}, headers=auth(tokens))
    assert r.status_code == 400 and "90 %" in r.json()["detail"]

    r = await client.put(f"{API}/reward-rule", json={"every": 1, "type": "currency", "value": "50"}, headers=auth(tokens))
    assert r.status_code == 200 and (r.json()["type"], Decimal(r.json()["value"])) == ("percent", Decimal(9))
    row = (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]
    assert "9\u00a0%" in row["message"] and "₽" not in row["message"]

    pv = (await client.post(f"{API}/actions/preview", json={"discount_type": "currency", "discount_value": "50",
                                                           "count_codes": 3}, headers=auth(tokens))).json()
    assert (pv["discount_type"], Decimal(pv["discount_value"])) == ("percent", Decimal(9))
    assert pv["ozon_request"]["discount_type"] == "PERCENT" and pv["ozon_request"]["discount_value"] == 9.0
    created = ozon.post("/v1/seller-actions/create/voucher").respond(200, json={"action_id": 778})
    added = ozon.post("/v1/seller-actions/products/add").respond(200, json={})
    ozon.post("/v1/seller-actions/voucher/get").respond(200, json={})
    act = (await client.post(f"{API}/actions/{pv['id']}/apply", json={"confirmed": True}, headers=auth(tokens))).json()
    assert act["status"] == "applied"
    assert json.loads(created.calls[0].request.content)["discount_type"] == "PERCENT"
    items = json.loads(added.calls[0].request.content)["products"]
    assert items and all(p["discount_percent"] == 9.0 and "action_price" not in p for p in items)


async def test_old_ruble_records(client, tokens, sessions, ozon):
    """Сохранённое до правки: правило в ₽ действует процентом и не переписывается, старый предпросмотр в Ozon не уходит,
    акция в ₽ остаётся в истории."""
    from app.models.referral import ReferralAction, ReferralProgram
    store, _ = await ready(client, tokens, sessions)
    await client.put(f"{API}/reward-rule", json={"every": 1, "type": "percent", "value": "10"}, headers=auth(tokens))
    now = datetime.now(UTC)

    def action(status):
        return ReferralAction(user_id=store, status=status, title="Рубли", discount_type="currency",
                              discount_value=Decimal(50), date_start=today_msk(), date_end=today_msk() + timedelta(days=9),
                              count_codes=1, budget=50, products=[], created_at=now)
    async with sessions() as db:
        prog = await db.get(ReferralProgram, store)
        prog.reward_type, prog.reward_value = "currency", Decimal(50)
        pv = action("preview")
        db.add_all([pv, action("applied")])
        await db.commit()
        pid = pv.id
    rule = (await client.get(f"{API}/settings", headers=auth(tokens))).json()["reward"]
    assert (rule["type"], Decimal(rule["value"]), Decimal(rule["saved_amount"])) == ("percent", Decimal(9), Decimal(50))
    assert "9\u00a0%" in (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]["message"]
    async with sessions() as db:
        assert (await db.get(ReferralProgram, store)).reward_type == "currency"  # само не переписалось

    sent = ozon.post("/v1/seller-actions/create/voucher").respond(200, json={"action_id": 1})
    r = await client.post(f"{API}/actions/{pid}/apply", json={"confirmed": True}, headers=auth(tokens))
    assert r.status_code == 410 and "рассчитайте заново" in r.json()["detail"] and not sent.called
    rows = (await client.get(f"{API}/actions", headers=auth(tokens))).json()
    assert [(a["discount_type"], Decimal(a["discount_value"])) for a in rows] == [("currency", Decimal(50))]

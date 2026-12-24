"""Шаг 10.8: «Аналитика продаж» — события (цена, акция, нет остатка, снова в наличии), выгрузка в Excel; с 10.8a (решение
владельца 18.12.2026) таблица и цифры — по заказам, как в кабинете Ozon: заказано (с отменами), отменено (и после
отправки), возвращено (по номеру отправления), выкуплено, к прошлому периоду — по заказанным штукам."""
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from openpyxl import load_workbook

from app.engine import leaders as lead
from app.engine import sales_events as ev
from app.models.accrual import Accrual, AccrualDay, AccrualType
from app.models.posting import FBO, Posting, PostingItem, PostingSync
from app.models.price_change import APPLIED, MANUAL_SINGLE, PriceChange
from app.models.product import Product, ProductPrice
from app.models.promotion import Promotion, PromotionProduct
from app.models.report import Report
from app.models.sales_daily import SalesDaily
from app.models.warehouse import ProductStock, Warehouse
from app.services.sync.finance import MSK, today_msk
from tests.test_products import user_id_of

D = Decimal
D1, D2, D3, D4, D5 = (date(2026, 10, d) for d in (1, 2, 3, 4, 5))


# ── чистые функции ──
def test_price_changes_skip_empty_price():
    points = [(D1, D("100")), (D2, D("0")), (D3, D("120")), (D4, None), (D5, D("110"))]
    assert ev.price_changes(D("100"), points) == [(D3, D("100"), D("120")), (D5, D("120"), D("110"))]
    assert ev.price_changes(None, [(D1, D("100")), (D2, D("90"))]) == [(D2, D("100"), D("90"))]  # до периода не знали


def test_stock_changes_total_over_warehouses():
    points = [(D1, "w1", 0), (D2, "w2", 3), (D3, "w1", 2), (D4, "w2", 0), (D5, "w1", 0)]
    assert ev.stock_changes({"w1": 5, "w2": 0}, points) == [(D1, ev.STOCKOUT), (D2, ev.RESTOCK), (D5, ev.STOCKOUT)]
    assert ev.stock_changes({}, [(D1, "w1", 0), (D2, "w1", 4)]) == [(D2, ev.RESTOCK)]  # первое значение — только запомнить
    assert ev.stock_changes({}, [(D1, "w1", 3)]) == []


def test_events_by_day_one_or_many():
    a, b = ev.ProductRef(uuid.uuid4(), "A-1", None), ev.ProductRef(uuid.uuid4(), "B-2", None)
    raw = [ev.price_raw(D2, a, D("100"), D("120"), True), ev.price_raw(D2, b, D("50"), D("45"), False),
           ev.stock_raw(D1, ev.STOCKOUT, b), ev.promo_raw(D2, ev.PROMO_IN, a, uuid.uuid4(), "Распродажа", True)]
    events = ev.by_day(raw)
    assert [(e.day, e.kind, e.count) for e in events] == [(D1, "stockout", 1), (D2, "price", 2), (D2, "promo_in", 1)]
    assert events[0].title == "B-2 закончился на складах" and events[0].link == f"/dashboard/products/{b.id}"
    assert events[1].title == "Цена изменилась у 2 товаров" and events[1].link == "/dashboard/products/prices/history"
    assert [i.text for i in events[1].items] == ["↑ 100 ₽ → 120 ₽, через сервис", "↓ 50 ₽ → 45 ₽"]
    assert events[2].title == "A-1 вошёл в акцию «Распродажа» — Ozon добавил сам"
    [one] = ev.by_day([ev.price_raw(D2, a, D("100"), D("120"), False)])
    assert one.title == "Цена A-1 ↑ 100 ₽ → 120 ₽" and one.link == f"/dashboard/products/prices/history?product={a.id}"


def test_compare_qty_with_days_and_noise():
    assert lead.compare_qty(30, 120, 30, 30) == lead.QtyChange(D("120.0"), D("-75.0"), lead.DOWN)
    assert lead.compare_qty(60, 60, 30, 30).direction is None
    assert lead.compare_qty(3, 2, 30, 30).direction is None  # шум
    assert lead.compare_qty(40, 10, 30, 15) == lead.QtyChange(D("20.0"), D("100.0"), lead.UP)
    assert lead.compare_qty(5, 5, 30, 6) is None


# ── API ──
def auth(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def at(day: date, hour: int = 12) -> datetime:
    return datetime.combine(day, time(hour), MSK).astimezone(timezone.utc)


async def seed(sessions, uid) -> dict:
    """X: 2 шт. в день и сейчас, и раньше; 12 заказов по 2 шт. по 100 ₽ за последние 12 дней: 2 отменены (p-10 — после
    отправки), p-3 — 1 шт. вернули (строка возврата и в API, и в отчёте — это одна штука), p-0 ещё едет; в прошлом
    периоде — 10 заказов по 1 шт. (отправления загружены с −40 дня); цена 100 → 120 (через сервис) → 115.
    Y: 1 шт. в день (раньше — 4), 1 возврат; акция с −8 по −3 дня; остаток 5 → 0 (−6) → 10 (−2)."""
    today, now = today_msk(), datetime.now(timezone.utc)
    back = lambda n: today - timedelta(days=n)  # noqa: E731
    async with sessions() as db:
        x = Product(user_id=uid, ozon_product_id=1, ozon_sku=11, offer_id="X-1", name="Подшипник X", synced_at=now)
        y = Product(user_id=uid, ozon_product_id=2, ozon_sku=22, offer_id="Y-2", name="Подшипник Y", synced_at=now)
        w = Warehouse(user_id=uid, ozon_warehouse_id=7, name="Хоругвино", type="FBO", cluster_name="Москва", synced_at=now)
        db.add_all([x, y, w])
        await db.flush()
        for n in range(1, 61):
            day = back(n)
            db.add(AccrualDay(user_id=uid, day=day, synced_at=now, entries=1))
            y_qty = 1 if n <= 30 else 4
            for p, qty, price in ((x, 2, 100), (y, y_qty, 300)):
                db.add(SalesDaily(user_id=uid, day=day, offer_id=p.offer_id, product_id=p.id, qty_sold=qty,
                                  qty_returned=1 if (p is y and n == 4) else 0, revenue=D(qty * price),
                                  returns_amount=D(300) if (p is y and n == 4) else D(0), source="api", calculated_at=now))
        db.add(PostingSync(user_id=uid, scheme=FBO, loaded_from=back(40), synced_at=now))
        for i in range(12):
            status = "cancelled" if i >= 10 else "delivering" if i == 0 else "delivered"
            post = Posting(user_id=uid, scheme=FBO, posting_number=f"p-{i}", day=back(i + 1), status=status,
                           ordered_at=at(back(i + 1)), synced_at=now,
                           raw_json={"cancellation": {"cancelled_after_ship": i == 10}})
            post.items = [PostingItem(sku=11, offer_id="X-1", product_id=x.id, quantity=2, price=D(100))]
            db.add(post)
        for i in range(10):  # прошлый период: −40…−31 дня
            post = Posting(user_id=uid, scheme=FBO, posting_number=f"old-{i}", day=back(31 + i), status="delivered",
                           ordered_at=at(back(31 + i)), synced_at=now)
            post.items = [PostingItem(sku=11, offer_id="X-1", product_id=x.id, quantity=1, price=D(100))]
            db.add(post)
        db.add(AccrualType(id=901, name_ru="Возврат выручки"))
        report = Report(user_id=uid, filename="week.xlsx", report_type="accrual", summary_json={}, file_sha256="0" * 64,
                        file_size=1, uploaded_at=now, parsed_at=now)
        hidden = Report(user_id=uid, filename="old.xlsx", report_type="accrual", summary_json={}, file_sha256="1" * 64,
                        file_size=1, uploaded_at=now, parsed_at=now, deleted_at=now)
        db.add_all([report, hidden])
        await db.flush()
        for source, scope, rep, type_id, type_name in (("api", f"day:{back(1)}", None, 901, None),
                                                        ("xlsx", f"report:{report.id}", report.id, None, "Возврат выручки"),
                                                        ("xlsx", f"report:{hidden.id}", hidden.id, None, "Возврат выручки")):
            db.add(Accrual(user_id=uid, product_id=x.id if source == "api" else None, offer_id=None if source == "api" else "X-1",
                           posting_number="p-3", accrual_type_id=type_id, type_name=type_name, report_id=rep,
                           accrual_date=back(1), amount=D(-100), quantity=-1, source=source, sync_scope=scope, line_no=0))
        db.add(ProductPrice(product_id=x.id, snapshot_at=at(back(40)), price=D(100)))
        db.add(ProductPrice(product_id=x.id, snapshot_at=at(back(10), 13), price=D(120)))
        db.add(ProductPrice(product_id=x.id, snapshot_at=at(back(5)), price=D(115)))
        db.add(PriceChange(user_id=uid, product_id=x.id, offer_id="X-1", created_at=at(back(10)), change_type=MANUAL_SINGLE,
                           price_before=D(100), price_after=D(120), status=APPLIED, is_applied=True))
        promo = Promotion(user_id=uid, ozon_action_id=5, title="Распродажа", synced_at=now)
        db.add(promo)
        await db.flush()
        db.add(PromotionProduct(promotion_id=promo.id, product_id=y.id, action_price=D(250), is_active=True,
                                added_automatically=True, first_seen_at=at(back(8)), left_at=at(back(3)), synced_at=now))
        for when, present in ((back(45), 5), (back(6), 0), (back(2), 10)):
            db.add(ProductStock(product_id=y.id, warehouse_id=w.id, snapshot_at=at(when), present=present))
        await db.commit()
        return {"x": x.id, "y": y.id, "promo": promo.id}


async def test_api_sales_table_events_and_export(client, tokens, sessions):
    uid = await user_id_of(client, tokens)
    ids = await seed(sessions, uid)
    today = today_msk()
    back = lambda n: str(today - timedelta(days=n))  # noqa: E731
    period = {"date_from": back(30), "date_to": back(1)}
    get = lambda path, **kw: client.get(f"/api/v1/analytics/{path}", params={**period, **kw}, headers=auth(tokens))  # noqa: E731

    table = (await get("sales")).json()
    assert (table["days"], table["prev_days"], table["compared"]) == (30, 10, True)
    rows = {r["product"]["offer_id"]: r for r in table["items"]}
    assert list(rows) == ["X-1"]  # у Y заказов нет ни сейчас, ни раньше
    x = rows["X-1"]
    assert (x["ordered"], x["cancelled"], x["cancelled_after_ship"], x["returned"], x["bought"], x["in_transit"]) == (
        24, 4, 2, 1, 19, 2)  # возврат p-3 — одна штука, хотя строка есть и в API, и в отчёте (скрытый — не в счёт)
    assert (x["cancel_share"], x["return_share"], x["bought_share"]) == ("16.70", "4.20", "79.20")
    assert (x["ordered_sum"], x["avg_price"]) == ("2400.00", "100.00")
    assert (x["prev_ordered"], x["expected"], x["direction"]) == (10, "30.00", None)  # 24 против ожидаемых 30 — колебание
    t = table["totals"]
    assert (t["ordered"], t["cancelled"], t["returned"], t["bought"], t["postings"], t["lost_sum"]) == (24, 4, 1, 19, 12, "500.00")
    assert t["ordered"] == t["cancelled"] + t["returned"] + t["bought"]  # заказано = отменено + возвращено + выкуплено

    # те же цифры — в показателях страницы (outcomes=1), по дню заказа; дни без отправлений — пропуск, а не 0
    m = (await get("metrics", outcomes="true", compare="true")).json()
    mt = m["totals"]
    assert (mt["ordered_units"], mt["cancelled_units"], mt["cancelled_after_ship"], mt["order_returns"], mt["bought_units"],
            mt["in_transit"], mt["ordered_sum"], mt["order_avg_price"]) == (24, 4, 2, 1, 19, 2, "2400.00", "100.00")
    assert m["previous"]["totals"]["ordered_units"] == 10 and m["changes"]["ordered_units"] == "140.0"
    by_day = {p["date_from"]: p for p in m["points"]}
    assert (by_day[back(4)]["ordered_units"], by_day[back(4)]["order_returns"], by_day[back(4)]["bought_units"]) == (2, 1, 1)
    assert by_day[back(20)]["ordered_units"] == 0  # отправления за день загружены, заказов нет — ноль
    plain = (await get("metrics")).json()["totals"]
    assert plain["ordered_units"] is None  # без outcomes — не считаем (главной и другим страницам не нужно)

    events = (await get("sales/events")).json()
    assert [(e["day"], e["kind"]) for e in events] == [
        (back(10), "price"), (back(8), "promo_in"), (back(6), "stockout"), (back(5), "price"), (back(3), "promo_out"),
        (back(2), "restock")]
    assert events[0]["title"] == "Цена X-1 ↑ 100 ₽ → 120 ₽, через сервис"
    assert events[3]["title"] == "Цена X-1 ↓ 120 ₽ → 115 ₽"  # изменили в кабинете Ozon
    assert events[1]["title"] == "Y-2 вошёл в акцию «Распродажа» — Ozon добавил сам"
    assert events[1]["link"] == f"/dashboard/products/promotions/{ids['promo']}"
    only_y = (await get("sales/events", product_id=str(ids["y"]))).json()
    assert {e["kind"] for e in only_y} == {"promo_in", "stockout", "promo_out", "restock"}

    one = (await get("sales", product_id=str(ids["x"]))).json()
    assert [r["product"]["offer_id"] for r in one["items"]] == ["X-1"]

    r = await get("sales/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [ws.cell(1, c).value for c in (1, 3, 4, 6, 8)] == ["Артикул", "Заказано, шт.", "Отменено, шт.", "Возвращено, шт.",
                                                               "Выкуплено, шт."]
    assert [ws.cell(2, c).value for c in (1, 3, 4, 6, 8)] == ["X-1", 24, 4, 1, 19]
    assert ws.cell(4, 1).value == "Итого" and ws.cell(4, 8).value == 19  # итог — через пустую строку

    assert (await get("sales", product_id=str(uuid.uuid4()))).status_code == 404
    bad = {"date_from": back(1), "date_to": back(30)}
    assert (await client.get("/api/v1/analytics/sales", params=bad, headers=auth(tokens))).status_code == 400

"""Полная цена продаж и реальная комиссия Ozon (24.12.2026): проценты трат — от цены, от которой комиссию считает Ozon."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.engine.ozon_price import Collector
from app.models.accrual import Accrual
from app.models.pnl_snapshot import PnLSnapshot
from app.models.posting import Posting, PostingItem
from app.models.product import Product
from app.models.report import Report
from app.services.pnl_cache import cache
from tests.test_pnl_api import add_api_day, pnl, user_id
from tests.test_report_pnl import MONTH, WEEK, auth, upload

D = Decimal
WEEK_PRICE = {"full": "46328.00", "sales": 39, "missing": 0, "commission": "-21774.16", "returned": "22397.98"}


def collect(*lines):
    c = Collector()
    for line in lines:
        c.add(*line)
    return c.result()


def test_commission_before_and_after_points():
    """6004-2RS из отчёта владельца: 47 % от 1 026 ₽; после баллов остаётся 13,69 ₽."""
    p = collect(("Выручка", D("551.95"), D(1026), 1), ("Вознаграждение за продажу", D("-482.22")),
                ("Баллы за скидки", D("468.53")), ("Программы партнёров", D("5.52")))
    assert (p.full, p.commission, p.returned, p.commission + p.returned) == (
        D("1026.00"), D("-482.22"), D("468.53"), D("-13.69"))
    # с 1 декабря скидка — в самой комиссии, остаток — «Пересчёт стоимости услуг»
    p = collect(("Сумма реализации", D(1600), D(4000), 1), ("Вознаграждение за продажу", D("-20.80")),
                ("Пересчёт стоимости услуг", D(320)))
    assert (p.commission, p.returned) == (D("-20.80"), D("320.00"))


def test_returns_and_quantity():
    """Две штуки — двойная цена; строки возвратов (обратный знак) в реальную комиссию не входят."""
    p = collect(("Сумма реализации", D(1000), D(1500), 2), ("Вознаграждение за продажу", D(-1410)),
                ("Баллы за скидки", D(1300)), ("Возврат суммы реализации", D(-500), D(-1500), 1),
                ("Возврат вознаграждения", D(705)), ("Баллы за скидки", D(-650)), ("Пересчёт стоимости услуг", D(-10)))
    assert (p.full, p.sales, p.commission, p.returned) == (D("3000.00"), 1, D("-1410.00"), D("1300.00"))


def test_unknown_price():
    """Цены нет ни у одной продажи — базы нет; у части — берём цену покупателя и говорим, у скольких."""
    assert collect(("Выручка", D(500), None, 1)) is None and collect() is None
    p = collect(("Выручка", D(500), None, 1), ("Выручка", D(500), D(1000), 1))
    assert (p.full, p.sales, p.missing) == (D("1500.00"), 2, 1)


async def test_report_and_old_report(client, tokens, sessions):
    """Полная цена — в разборе; у отчёта, загруженного раньше, берётся из сохранённых строк. В реализации её нет."""
    report = await upload(client, tokens, WEEK)
    assert report["summary"]["ozon_price"] == WEEK_PRICE
    async with sessions() as db:
        row = (await db.execute(select(Report))).scalar_one()
        row.summary_json = {k: v for k, v in row.summary_json.items() if k != "ozon_price"}
        await db.commit()
    old = (await client.get(f"/api/v1/reports/{report['id']}", headers=auth(tokens))).json()
    assert old["summary"]["ozon_price"] == WEEK_PRICE
    assert (await pnl(client, tokens))["ozon_price"] == WEEK_PRICE
    assert (await upload(client, tokens, MONTH))["summary"]["ozon_price"] is None


@pytest.mark.parametrize("seller, order, full, missing", [
    ("1000", None, "2000.00", 0),  # из начисления, 2 шт.
    ("500", "1000", "2000.00", 0),  # в начислении цена со скидкой — берём из заказа
    (None, "1000", "2000.00", 0),
    (None, None, None, None),
])
async def test_api_prices(client, tokens, sessions, seller, order, full, missing):
    uid = await user_id(client, tokens)
    day = date(2026, 12, 3)
    await add_api_day(sessions, uid, day, [
        ("Сумма реализации", "1000", 2, "A"), ("Вознаграждение за продажу", "-100", 2, "A"), ("Логистика", "-200", 2, "A")])
    now = datetime.now(timezone.utc)
    async with sessions() as db:
        product = (await db.execute(select(Product))).scalar_one()
        # товар другого SKU в той же записи не мешает
        other = {"sku": 1, "commission": {"seller_price": {"amount": "9999"}}}
        raw = {"posting": {"products": [other, {"sku": product.ozon_sku, "commission": {
            "seller_price": {"amount": seller} if seller else None}}]}}
        await db.execute(update(Accrual).values(raw_json=raw, posting_number="N-1", sku=product.ozon_sku))
        if order:
            post = Posting(user_id=uid, scheme="FBO", posting_number="N-1", status="delivered", day=day,
                           ordered_at=now, synced_at=now)
            post.items = [PostingItem(offer_id="A", product_id=product.id, quantity=2, price=D(order))]
            db.add(post)
        await db.commit()
    body = await pnl(client, tokens, "2026-12-03", "2026-12-03")
    logistics = next(r for r in body["statement"]["rows"] if r["key"] == "logistics")
    if full is None:  # цены нет — проценты, как раньше, от выручки
        assert body["ozon_price"] is None and logistics["pct"] == "-20.00"
    else:
        assert (body["ozon_price"]["full"], body["ozon_price"]["missing"]) == (full, missing)
        assert logistics["pct"] == "-10.00"


async def test_old_snapshot_keeps_figures(client, tokens, sessions):
    """Итог закрытого месяца, сохранённый раньше: суммы не пересчитываются, добавляется только полная цена."""
    await upload(client, tokens, WEEK)
    await pnl(client, tokens, "2026-09-01", "2026-09-30")
    async with sessions() as db:
        snap = (await db.execute(select(PnLSnapshot))).scalar_one()
        data = {k: v for k, v in snap.data_json.items() if k != "ozon_price"}
        snap.data_json = {**data, "auto_total": "12345.67"}  # метка: суммы — из снимка
        uid: uuid.UUID = snap.user_id
        await db.commit()
    await cache.invalidate(uid)
    body = await pnl(client, tokens, "2026-09-01", "2026-09-30")
    assert body["from_snapshot"] and body["auto_total"] == "12345.67" and body["ozon_price"] == WEEK_PRICE
    async with sessions() as db:
        assert (await db.execute(select(PnLSnapshot))).scalar_one().data_json["ozon_price"] == WEEK_PRICE

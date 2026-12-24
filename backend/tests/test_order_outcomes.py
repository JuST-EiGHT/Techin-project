"""Шаг 10.8a: чем закончились заказы — как в кабинете Ozon, по дню заказа: заказано (с отменами), отменено (и после
отправки), возвращено (по номеру отправления), выкуплено = заказано − отменено − возвращено (с теми, что ещё едут)."""
from datetime import date
from decimal import Decimal

from app.engine import order_outcomes as oo

D = Decimal
DAY1, DAY2 = date(2026, 12, 1), date(2026, 12, 2)


def item(posting, offer="A", qty=1, price="100", status="delivered", day=DAY1, after_ship=False):
    return oo.Item(posting, day, offer, qty, None if price is None else D(price), status, after_ship)


def test_like_ozon_ordered_cancelled_returned_bought():
    """Как на снимке кабинета: заказано 96, отменено 10, возвращено 2 → выкуплено 84 = 96 − 10 − 2 (87,5 %)."""
    items = [item(f"P{i}") for i in range(84)]  # доставлены
    items += [item(f"C{i}", status="cancelled", after_ship=i < 4) for i in range(10)]  # 4 — отменены после отправки
    items += [item("R1"), item("R2")]  # доставлены и возвращены
    o = oo.by_day(oo.outcomes(items, [oo.Returned("R1", "A", 1), oo.Returned("R2", None, -1)]))[DAY1]
    assert (o.ordered, o.cancelled, o.cancelled_after_ship, o.returned, o.bought) == (96, 10, 4, 2, 84)
    assert (o.ordered_sum, o.lost_sum, o.bought_sum) == (D(9600), D(1200), D(8400))
    assert o.in_transit == 0 and len(o.postings) == 96


def test_in_transit_counts_as_bought_until_cancelled():
    """Едет к покупателю — не отменён и не возвращён: в «выкуплено», как у Ozon, и отдельно — «в пути»."""
    o = oo.by_day(oo.outcomes([item("P1", qty=3, status="delivering"), item("P2", status="awaiting_deliver")], []))[DAY1]
    assert (o.ordered, o.bought, o.in_transit) == (4, 4, 4)


def test_returns_matched_to_posting_and_capped():
    """Возврат — к позиции своего отправления и своему товару; не больше, чем штук в позиции; у отменённого — нет;
    без артикула при нескольких товарах — не гадаем; чужое отправление — мимо."""
    items = [
        item("P1", "A", qty=2), item("P1", "B", qty=1),  # в P1 два товара
        item("P2", "A", qty=1, status="cancelled"),
        item("P3", "A", qty=1, price=None),  # цены нет — штуки считаем, сумму нет
    ]
    returns = [
        oo.Returned("P1", "A", 5),  # больше, чем было, — только 2
        oo.Returned("P1", None, 1),  # чей — не сказано, товаров два
        oo.Returned("P2", "A", 1),  # отменённое — возврата нет
        oo.Returned("P3", None, 1),
        oo.Returned("OTHER", "A", 1),
    ]
    rows = oo.outcomes(items, returns)
    a, b = rows[(DAY1, "A")], rows[(DAY1, "B")]
    assert (a.ordered, a.cancelled, a.returned, a.bought) == (4, 1, 3, 0)
    assert (a.ordered_sum, a.returned_sum) == (D(300), D(200))  # у P3 цены нет
    assert (b.returned, b.bought) == (0, 1)


def test_by_day_and_offer():
    rows = oo.outcomes([item("P1", "A"), item("P2", "B", day=DAY2), item("P3", "A", day=DAY2)], [])
    assert {d: o.ordered for d, o in oo.by_day(rows).items()} == {DAY1: 1, DAY2: 2}
    assert {k: o.ordered for k, o in oo.by_offer(rows).items()} == {"A": 2, "B": 1}


def test_is_cancelled():
    for s in ("cancelled", "cancelled_from_split_pending", "not_accepted"):
        assert oo.is_cancelled(s)
    for s in ("delivered", "delivering", "awaiting_packaging"):
        assert not oo.is_cancelled(s)

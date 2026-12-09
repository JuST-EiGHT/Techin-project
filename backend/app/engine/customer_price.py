"""Цена для покупателя и СПП (шаг 4.3b). Чистые функции — без БД и HTTP.

Цена для покупателя — «Цена на сайте» из кабинета Ozon: со скидкой за счёт Ozon и с акциями. СПП — скидка Ozon в
процентах от вашей цены (той, что в строке «Ваша цена» на странице товара):
    СПП = (ваша цена − цена для покупателя) / ваша цена × 100, до целого процента.
Цена для покупателя выше вашей — это не «отрицательная скидка»: СПП не показываем (`higher`), а объясняем почему.
Нет одной из цен — нет СПП (не 0). Только для показа: прибыль, маржа и минимальная цена считаются от вашей цены.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class Spp:
    pct: int | None  # скидка Ozon, целые %; None — нет данных или цена для покупателя выше вашей
    higher: bool = False  # цена для покупателя выше вашей — вместо СПП «—» с пояснением


NO_SPP = Spp(None)


def _positive(value: Decimal | None) -> Decimal | None:
    return value if value is not None and value > 0 else None


def spp(price: Decimal | None, customer_price: Decimal | None) -> Spp:
    """СПП от вашей цены. Цены 0 или нет — «нет данных»; ровно равные — 0 %."""
    price, customer_price = _positive(price), _positive(customer_price)
    if price is None or customer_price is None:
        return NO_SPP
    if customer_price > price:
        return Spp(None, higher=True)
    pct = ((price - customer_price) / price * 100).quantize(Decimal(1), ROUND_HALF_UP)
    return Spp(int(pct))


@dataclass(frozen=True)
class Point:
    """Снимок на день по Москве: новая запись — только при изменении, поэтому цена держится до следующего снимка."""

    day: date
    value: Decimal | None


def by_day(points: list[Point], date_from: date, date_to: date) -> dict[date, Decimal | None]:
    """Значение на конец каждого дня — последний снимок не позже дня. До первого снимка и после снимка «нет цены» —
    None (нет данных), а не 0. Снимки — в любом порядке; в один день — последний по списку."""
    ordered = sorted(enumerate(points), key=lambda p: (p[1].day, p[0]))
    out: dict[date, Decimal | None] = {}
    i, current = 0, None
    day = date_from
    while day <= date_to:
        while i < len(ordered) and ordered[i][1].day <= day:
            current = ordered[i][1]
            i += 1
        out[day] = _positive(current.value) if current else None
        day += timedelta(days=1)
    return out


def history(own: list[Point], customer: list[Point], date_from: date, date_to: date) -> list[dict]:
    """График «Цена для покупателя» рядом с вашей ценой: по дням — обе цены и СПП между ними."""
    mine, theirs = by_day(own, date_from, date_to), by_day(customer, date_from, date_to)
    out = []
    for day in mine:
        s = spp(mine[day], theirs[day])
        out.append({"date": day, "price": mine[day], "customer_price": theirs[day], "spp_pct": s.pct,
                    "spp_higher": s.higher})
    return out

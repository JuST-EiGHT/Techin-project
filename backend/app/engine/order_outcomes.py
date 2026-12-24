"""Чем закончились заказы (шаг 10.8a, решение владельца 18.12.2026) — как в кабинете Ozon: всё по дню заказа.

Заказ берём из отправлений (шаг 5.2): позиция = товар отправления, штуки и цена в нём, статус отправления.
- **Заказано** — все штуки, заказанные за день, вместе с отменёнными (у Ozon — «Заказано товаров»).
- **Отменено** — штуки отправлений со статусом отмены (`cancelled…`, `not_accepted`). После отправки (Ozon: признак
  `cancelled_after_ship` — отменили в пути или не забрали в пункте выдачи) — отдельной цифрой внутри отменённых.
- **Возвращено** — покупку из этого заказа вернули: начисление «Возврат выручки» по номеру отправления (в любой день
  после заказа). Не больше, чем штук в позиции; у отменённого отправления возврата не бывает.
- **Выкуплено** = заказано − отменено − возвращено, как у Ozon: сюда входят и заказы, которые ещё едут (они не
  отменены), — их число отдельно, «в пути».
Суммы — по цене товара в отправлении × штуки; у позиции без цены сумма не считается (штуки — считаются).
"""
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)
DELIVERED = "delivered"


def is_cancelled(status: str) -> bool:
    """Отмена у Ozon: cancelled, cancelled_from_split_pending …, а также «не принято на сортировочном центре»."""
    return status.startswith("cancelled") or status == "not_accepted"


@dataclass(frozen=True)
class Item:
    """Позиция отправления: номер, день заказа (по Москве), артикул, штуки, цена, статус, отменено ли после отправки."""

    posting: str
    day: date
    offer_id: str | None
    qty: int
    price: Decimal | None
    status: str
    after_ship: bool = False


@dataclass(frozen=True)
class Returned:
    """Возврат покупки: номер отправления, артикул (если есть в начислении), штуки."""

    posting: str
    offer_id: str | None
    qty: int


@dataclass
class Outcome:
    """Итог по дню (и товару): штуки и суммы. Складывается через add."""

    ordered: int = 0
    ordered_sum: Decimal = ZERO
    cancelled: int = 0
    cancelled_sum: Decimal = ZERO
    cancelled_after_ship: int = 0
    returned: int = 0
    returned_sum: Decimal = ZERO
    in_transit: int = 0  # не отменено и ещё не доставлено
    postings: set[str] = field(default_factory=set)  # отправлений в заказах (с отменами)

    @property
    def bought(self) -> int:
        return self.ordered - self.cancelled - self.returned

    @property
    def bought_sum(self) -> Decimal:
        return self.ordered_sum - self.cancelled_sum - self.returned_sum

    @property
    def lost_sum(self) -> Decimal:
        """«Потеря оборота» Ozon: отменено и возвращено по цене заказа."""
        return self.cancelled_sum + self.returned_sum

    def add(self, other: "Outcome") -> None:
        for f in fields(self):
            if f.name == "postings":
                self.postings |= other.postings
            else:
                setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))


def _returned_by_item(items: list[Item], returns: Iterable[Returned]) -> dict[int, int]:
    """Индекс позиции → возвращено штук. Возврат без артикула — позиции отправления, если товар в нём один; у отменённого
    отправления возврата нет; больше, чем штук в позиции, не возвращается."""
    by_posting: dict[str, list[int]] = {}
    for i, it in enumerate(items):
        by_posting.setdefault(it.posting, []).append(i)
    out: dict[int, int] = {}
    for r in returns:
        idx = [i for i in by_posting.get(r.posting, []) if not is_cancelled(items[i].status)]
        if r.offer_id:
            idx = [i for i in idx if items[i].offer_id == r.offer_id]
        elif len({items[i].offer_id for i in idx}) > 1:
            continue  # в отправлении несколько товаров, а чей возврат — не сказано: не гадаем
        left = abs(r.qty) or 1
        for i in idx:
            take = min(left, items[i].qty - out.get(i, 0))
            if take > 0:
                out[i] = out.get(i, 0) + take
                left -= take
            if left == 0:
                break
    return out


def outcomes(items: list[Item], returns: Iterable[Returned]) -> dict[tuple[date, str | None], Outcome]:
    """(день заказа, артикул) → итог: заказано, отменено (и после отправки), возвращено, в пути — штуки и суммы."""
    returned = _returned_by_item(items, returns)
    out: dict[tuple[date, str | None], Outcome] = {}
    for i, it in enumerate(items):
        o = out.setdefault((it.day, it.offer_id), Outcome())
        o.postings.add(it.posting)
        o.ordered += it.qty
        price = it.price
        if price is not None:
            o.ordered_sum += price * it.qty
        if is_cancelled(it.status):
            o.cancelled += it.qty
            o.cancelled_after_ship += it.qty if it.after_ship else 0
            if price is not None:
                o.cancelled_sum += price * it.qty
            continue
        back = returned.get(i, 0)
        o.returned += back
        if price is not None:
            o.returned_sum += price * back
        if it.status != DELIVERED:
            o.in_transit += it.qty - back
    return out


def by_day(rows: dict[tuple[date, str | None], Outcome]) -> dict[date, Outcome]:
    out: dict[date, Outcome] = {}
    for (day, _offer), o in rows.items():
        out.setdefault(day, Outcome()).add(o)
    return out


def by_offer(rows: dict[tuple[date, str | None], Outcome]) -> dict[str | None, Outcome]:
    out: dict[str | None, Outcome] = {}
    for (_day, offer), o in rows.items():
        out.setdefault(offer, Outcome()).add(o)
    return out

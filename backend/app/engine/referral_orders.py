"""Реферальная программа, шаг 11.8: покупки друзей участника. Чистый модуль.

Заказ друга — строка отчёта Ozon «по заказам» с кодом участника в Content (`ref_<код>`, engine/referral). Номер заказа в
отчёте Ozon частично скрыт: `****4821-0137` — видны последние 4 цифры первой части и вторая часть. По ним, SKU и дню
заказ находится в отправлениях (5.2) и начислениях (1.4) магазина; засчитывается только выкупленный и не возвращённый:
- «выручка» по отправлению с этим SKU — покупатель получил товар (выкуплен);
- «возврат выручки» — вернул (не засчитывается);
- нет начислений: отправление отменено — отменён; доставлено — выкуплен; другое — ждём выкупа;
- не нашли — «нет в данных Ozon» (обновите отправления и начисления); несколько разных заказов подходят и день не
  помогает — «не определить»; номера нет (отчёт без «Детализации по заказам») — «не проверить»."""
import re
from dataclasses import dataclass, field
from datetime import date

BOUGHT, RETURNED, CANCELLED, WAITING, NOT_FOUND, AMBIGUOUS, NO_NUMBER = (
    "bought", "returned", "cancelled", "waiting", "not_found", "ambiguous", "no_number")
TITLES = {
    BOUGHT: "Выкуплен", RETURNED: "Возврат", CANCELLED: "Отменён", WAITING: "Ждём выкупа",
    NOT_FOUND: "Нет в данных Ozon", AMBIGUOUS: "Не определить", NO_NUMBER: "Не проверить",
}
HINTS = {
    NOT_FOUND: "Заказа нет в загруженных отправлениях и начислениях — обновите их в окне «Синхронизация».",
    AMBIGUOUS: "Под скрытый номер подходят несколько заказов этого товара — проверьте в кабинете Ozon.",
    NO_NUMBER: "В отчёте нет листа «Детализация по заказам» (или заказ до 09.04.2025) — номера заказа нет.",
    WAITING: "Покупатель ещё не получил товар — засчитаем после выкупа.",
    CANCELLED: "Заказ отменён — не засчитывается.",
    RETURNED: "Товар вернули — не засчитывается.",
}
_MASKED = re.compile(r"^\**\s*(\d{1,12})-(\d{1,6})$")


def masked_key(number: str | None) -> tuple[str, str] | None:
    """`****4821-0137` → ('4821', '0137'); полный `12345678-0137` — тоже (видимые цифры — все). Иначе None."""
    m = _MASKED.match((number or "").strip())
    return (m.group(1), m.group(2)) if m else None


def order_of(posting_number: str | None) -> str | None:
    """Номер заказа из номера отправления: `12345678-0137-1` → `12345678-0137`."""
    parts = (posting_number or "").strip().split("-")
    if len(parts) >= 2 and all(p.isdigit() for p in parts[:2]):
        return f"{parts[0]}-{parts[1]}"
    return None


def fits(key: tuple[str, str], order_number: str | None) -> bool:
    if not order_number:
        return False
    head, _, tail = order_number.partition("-")
    return tail == key[1] and head.endswith(key[0])


@dataclass
class Candidate:
    """Заказ магазина: из отправлений (статус, день) и начислений (выручка, возврат) — по номеру заказа."""

    order_number: str
    skus: set[int] = field(default_factory=set)
    day: date | None = None
    status: str | None = None  # статус отправления Ozon
    revenue: set[int] = field(default_factory=set)  # SKU с начислением «выручка»
    returned: set[int] = field(default_factory=set)  # SKU с «возвратом выручки»


@dataclass(frozen=True)
class Verdict:
    status: str
    order_number: str | None  # найденный полный номер заказа
    title: str
    hint: str | None


def _cancelled(status: str | None) -> bool:
    return bool(status) and (status.startswith("cancelled") or status == "not_accepted")


def verdict(number: str | None, sku: int | None, day: date, candidates: list[Candidate]) -> Verdict:
    key = masked_key(number)
    if key is None:
        return Verdict(NO_NUMBER, None, TITLES[NO_NUMBER], HINTS[NO_NUMBER])
    found = [c for c in candidates if fits(key, c.order_number) and (sku is None or not c.skus or sku in c.skus)]
    if len(found) > 1:
        near = [c for c in found if c.day is not None and abs((c.day - day).days) <= 1]
        found = near if near else found
    if not found:
        return Verdict(NOT_FOUND, None, TITLES[NOT_FOUND], HINTS[NOT_FOUND])
    if len(found) > 1:
        return Verdict(AMBIGUOUS, None, TITLES[AMBIGUOUS], HINTS[AMBIGUOUS])
    c = found[0]
    if (sku in c.returned) if sku else c.returned:
        status = RETURNED
    elif (sku in c.revenue) if sku else c.revenue:
        status = BOUGHT
    elif _cancelled(c.status):
        status = CANCELLED
    elif c.status == "delivered":
        status = BOUGHT
    else:
        status = WAITING
    return Verdict(status, c.order_number, TITLES[status], HINTS.get(status))

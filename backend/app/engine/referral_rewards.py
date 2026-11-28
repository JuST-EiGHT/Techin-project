"""Реферальная программа, шаг 11.9: награды промокодами. Чистый модуль.

Решение владельца 27.11.2026: награда — промокод со скидкой, но только если рентабельность не уходит в минус. Скидку
оплачивает продавец: Ozon считает комиссию и прочее от цены со скидкой. Поэтому каждый товар проверяется калькулятором
цены 4.2 при цене со скидкой: прибыль с продажи не ниже «минимальной допустимой прибыли» (настройка 10.26, по умолчанию
0 ₽). Не прошёл — в акцию не попадает (причина — в предпросмотре)."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

PERCENT, CURRENCY = "percent", "currency"
DEFAULT_EVERY = 1  # промокод — за каждую выкупленную покупку друга
DEFAULT_TYPE = PERCENT
DEFAULT_VALUE = Decimal(10)
MAX_PERCENT = Decimal(90)
MAX_CODES = 1000
DEFAULT_DAYS = 90
CENT = Decimal("0.01")
OZON_TYPE = {PERCENT: "PERCENT", CURRENCY: "CURRENCY"}


class RewardError(ValueError):
    """Текст — для пользователя."""


@dataclass(frozen=True)
class Rule:
    every: int = DEFAULT_EVERY
    type: str = DEFAULT_TYPE
    value: Decimal = DEFAULT_VALUE


def check_rule(every: int | None, type_: str | None, value: Decimal | None) -> Rule:
    if every is None or every < 1 or every > 100:
        raise RewardError("Награда — за каждые 1–100 выкупленных покупок друзей")
    if type_ not in (PERCENT, CURRENCY):
        raise RewardError("Скидка — в процентах или в рублях")
    check_discount(type_, value)
    return Rule(every, type_, Decimal(value))


def check_discount(type_: str, value: Decimal | None) -> None:
    if value is None or value <= 0:
        raise RewardError("Укажите размер скидки — больше нуля")
    if type_ == PERCENT and value > MAX_PERCENT:
        raise RewardError(f"Скидка в процентах — не больше {MAX_PERCENT:g} %")


def earned(bought: int, every: int) -> int:
    """Сколько наград положено за выкупленные покупки друзей."""
    return bought // every if every > 0 else 0


def discounted(price: Decimal, type_: str, value: Decimal) -> Decimal:
    """Цена для покупателя с промокодом; не ниже копейки."""
    if type_ == PERCENT:
        out = price * (Decimal(100) - value) / Decimal(100)
    else:
        out = price - value
    return max(out, CENT).quantize(CENT, ROUND_HALF_UP)


def max_safe_percent(price: Decimal, breakeven: Decimal | None) -> Decimal | None:
    """Наибольшая скидка в %, при которой цена не ниже цены без убытка (для подсказки «можно до N %»)."""
    if breakeven is None or price <= 0 or breakeven >= price:
        return Decimal(0) if breakeven is not None else None
    return ((price - breakeven) / price * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)


@dataclass(frozen=True)
class ProductCheck:
    ok: bool
    reason: str | None


def check_product(price: Decimal | None, unit_profit: Decimal | None, missing: list[str], min_profit: Decimal) -> ProductCheck:
    if price is None or price <= 0:
        return ProductCheck(False, "Нет цены в Ozon — обновите товары")
    if unit_profit is None:
        why = "; ".join(missing) if missing else "не хватает данных для расчёта"
        return ProductCheck(False, f"Прибыль не посчитать: {why}")
    if unit_profit < min_profit:
        what = "в минус" if unit_profit < 0 else f"меньше минимальной прибыли {min_profit} ₽"
        return ProductCheck(False, f"С промокодом прибыль с продажи {unit_profit} ₽ — {what}")
    return ProductCheck(True, None)


def check_action(type_: str, value: Decimal, start: date, end: date, codes: int, today: date) -> None:
    check_discount(type_, value)
    if start < today:
        raise RewardError("Начало акции — не раньше сегодняшнего дня")
    if end <= start:
        raise RewardError("Окончание акции — позже начала")
    if (end - start).days > 365:
        raise RewardError("Акция — не дольше года")
    if not 1 <= codes <= MAX_CODES:
        raise RewardError(f"Промокодов — от 1 до {MAX_CODES}")


def default_budget(type_: str, value: Decimal, prices: list[Decimal], codes: int) -> int:
    """Бюджет акции (Ozon остановит акцию, когда он кончится): каждый код — по самой дорогой цене из акции."""
    if not prices:
        return 0
    top = max(prices)
    one = top * value / 100 if type_ == PERCENT else min(value, top)
    return int((one * codes).to_integral_value(ROUND_CEILING))


def default_dates(today: date) -> tuple[date, date]:
    return today, today + timedelta(days=DEFAULT_DAYS)

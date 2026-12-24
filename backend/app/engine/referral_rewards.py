"""Реферальная программа, шаг 11.9: награды промокодами. Чистый модуль.

Решение владельца 27.11.2026: награда — промокод со скидкой, но только если рентабельность не уходит в минус. Скидку
оплачивает продавец: Ozon считает комиссию и прочее от цены со скидкой. Поэтому каждый товар проверяется калькулятором
цены 4.2 при цене со скидкой: прибыль с продажи не ниже «минимальной допустимой прибыли» (настройка 10.26, по умолчанию
0 ₽). Не прошёл — в акцию не попадает (причина — в предпросмотре).

С 17.11.2026 Ozon принимает скидку по промокоду только в процентах. Продавец может ввести рубли (решение владельца
24.12.2026) — сервис подбирает целый процент, при котором у товара с обычной для магазина ценой (медиана) выйдет
примерно столько же (`percent_for`)."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from statistics import median

PERCENT, CURRENCY = "percent", "currency"
DEFAULT_EVERY = 1  # промокод — за каждую выкупленную покупку друга
DEFAULT_TYPE = PERCENT
DEFAULT_VALUE = Decimal(10)
MAX_PERCENT = Decimal(90)
MAX_CODES = 1000
DEFAULT_DAYS = 90
CENT = Decimal("0.01")
OZON_PERCENT = "PERCENT"  # `discount_type`: CURRENCY Ozon убрал 17.11.2026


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
    if type_ != PERCENT:
        raise RewardError("Ozon принимает скидку по промокоду только в процентах")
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


@dataclass(frozen=True)
class RubPercent:
    """Процент вместо рублей: сколько ₽ он даёт у обычного, самого дешёвого и самого дорогого товара."""

    amount: Decimal  # сколько ₽ хотел продавец
    percent: Decimal
    typical_price: Decimal
    typical_off: Decimal
    min_off: Decimal
    max_off: Decimal


def percent_for(amount: Decimal, prices: list[Decimal]) -> RubPercent:
    """Желаемая скидка в ₽ → целый процент (не меньше 1) по медиане цен: один дорогой товар её не сдвигает."""
    check_discount(CURRENCY, amount)
    prices = [p for p in prices if p > 0]
    if not prices:
        raise RewardError("Нет цен товаров, чтобы подобрать процент, — обновите товары из Ozon или введите скидку в процентах")
    typical = Decimal(median(prices)).quantize(CENT, ROUND_HALF_UP)
    pct = max((amount / typical * 100).quantize(Decimal(1), ROUND_HALF_UP), Decimal(1))
    if pct > MAX_PERCENT:
        raise RewardError(f"{rub(amount)} — больше {MAX_PERCENT:g} % обычной цены ваших товаров ({rub(typical)}). "
                          "Уменьшите скидку")

    def off(price: Decimal) -> Decimal:
        return price - discounted(price, pct)
    return RubPercent(amount, pct, typical, off(typical), off(min(prices)), off(max(prices)))


def rub(v: Decimal) -> str:
    return f"{v:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " ₽"


def discounted(price: Decimal, percent: Decimal) -> Decimal:
    """Цена для покупателя с промокодом; не ниже копейки."""
    out = price * (Decimal(100) - percent) / Decimal(100)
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


def check_action(percent: Decimal, start: date, end: date, codes: int, today: date) -> None:
    check_discount(PERCENT, percent)
    if start < today:
        raise RewardError("Начало акции — не раньше сегодняшнего дня")
    if end <= start:
        raise RewardError("Окончание акции — позже начала")
    if (end - start).days > 365:
        raise RewardError("Акция — не дольше года")
    if not 1 <= codes <= MAX_CODES:
        raise RewardError(f"Промокодов — от 1 до {MAX_CODES}")


def default_budget(percent: Decimal, prices: list[Decimal], codes: int) -> int:
    """Бюджет акции (Ozon остановит акцию, когда он кончится): каждый код — по самой дорогой цене из акции."""
    if not prices:
        return 0
    return int((max(prices) * percent / 100 * codes).to_integral_value(ROUND_CEILING))


def default_dates(today: date) -> tuple[date, date]:
    return today, today + timedelta(days=DEFAULT_DAYS)

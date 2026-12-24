"""Общая предельная цена товара в акциях Ozon (шаг 9.2b, `docs/prompts/9.2b_limit_price.md`). Без БД и HTTP.

Справка Ozon (текст прислал владелец 24.12.2026): «Эластичный бустинг» и «Скидка на сток» («Максимальный бустинг»,
«усиление») управляются предельной ценой товара — одной на все такие акции. Цена не выше порога акции — товар участвует,
выше — выходит; количество ограничить нельзя. У остальных акций (распродажа стока, промокоды, дополнительная скидка) —
свои условия, здесь их не считаем.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.engine.promo_ladder import day_text, rub
from app.engine.promotions import is_boosting, is_whole_stock


def is_common_price(title: str | None, action_type: str | None) -> bool:
    """Акция управляется общей предельной ценой товара."""
    return is_whole_stock(title, action_type) or is_boosting(title, action_type)


@dataclass(frozen=True)
class Offer:
    """Товар в акции с общей ценой: участник или кандидат (по последней загрузке акций)."""

    key: str
    title: str
    threshold: Decimal | None  # порог: максимальная цена для участия; None — Ozon не сообщил
    participating: bool
    start: datetime | None = None
    end: datetime | None = None
    freeze: datetime | None = None


@dataclass(frozen=True)
class Effect:
    joins: list[Offer]  # войдёт: порог не ниже новой цены, а прежняя была выше
    leaves: list[Offer]  # выйдет: новая цена выше порога
    frozen: list[Offer]  # участвует, акция заморожена, а цену поднимают
    unknown: list[Offer]  # участвует, порога Ozon не сообщил


def effect(offers: Iterable[Offer], before: Decimal | None, after: Decimal, now: datetime) -> Effect:
    """Что станет с участием, если предельная цена товара изменится с before на after."""
    out = Effect([], [], [], [])
    if before == after:
        return out
    for o in offers:
        if o.end is not None and o.end <= now:
            continue
        if o.participating:
            if o.freeze is not None and o.freeze <= now and before is not None and after > before:
                out.frozen.append(o)
            elif o.threshold is None:
                out.unknown.append(o)
            elif after > o.threshold:
                out.leaves.append(o)
        elif o.threshold is not None and after <= o.threshold and (before is None or before > o.threshold):
            out.joins.append(o)
    return out


def _names(items: list[Offer], now: datetime) -> str:
    return ", ".join(
        f"«{o.title}»" + (f" (порог {rub(o.threshold)}" + (f", с {day_text(o.start)}" if o.start and o.start > now else "")
                          + ")" if o.threshold is not None else "")
        for o in items)


def texts(e: Effect, now: datetime) -> list[str]:
    """Предупреждения для предпросмотра. Пусто — участие в акциях с общей ценой не меняется."""
    out = []
    if e.joins:
        out.append(f"По этой цене товар войдёт в акции: {_names(e.joins, now)}. Количество в них не ограничить: по этой "
                   "цене может уйти весь остаток.")
    if e.leaves:
        out.append(f"По этой цене товар выйдет из акций: {_names(e.leaves, now)}.")
    if e.frozen:
        out.append(f"Акции заморожены, повышать в них цену Ozon не даёт: {_names(e.frozen, now)}.")
    if e.unknown:
        out.append(f"Ozon не сообщил порог, проверьте участие после изменения: {_names(e.unknown, now)}.")
    return out


def entry_text(price: Decimal, before: Decimal | None) -> str:
    """Предупреждение при входе в акцию с общей ценой или изменении цены в ней."""
    was = f" вместо {rub(before)}" if before is not None else ""
    return (f"В этой акции своей цены нет: {rub(price)} станет предельной ценой товара{was} и будет действовать во всех "
            "бустингах. После конца акции цена сама не поднимется.")


def restriction_text(price: Decimal, restriction: Decimal | None) -> str | None:
    """«Ограничение для акций» Ozon опускает вслед за предельной ценой."""
    if restriction is None or restriction <= price:
        return None
    return f"Ограничение для акций в Ozon опустится с {rub(restriction)} до {rub(price)} вместе с ценой."

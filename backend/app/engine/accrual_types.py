"""Какая строка начислений Ozon — продажа, а какая — возврат продажи. Одно правило для разбора отчёта, P&L, «Прибыли по
товарам», продаж по дням, налога, долгов поставщикам и реферальной программы.

Ozon переименовал строку продажи в отчёте по начислениям: раньше — «Выручка», с ноября 2026 — «Сумма реализации»
(решение владельца 03.12.2026: новые отчёты считаются по «Сумме реализации», старые с «Выручкой» — как раньше).
Возврат продажи в новом формате в выгрузках владельца ещё не встречался: «Возврат суммы реализации» — по аналогии,
проверить на первом отчёте с возвратом.
"""
from app.integrations.xlsx.common import norm

REVENUE, RETURN = "выручка", "возврат выручки"  # канонические виды (как назывались раньше)
REVENUE_NAMES = (REVENUE, "сумма реализации")
RETURN_NAMES = (RETURN, "возврат суммы реализации")


def sale_kind(type_name: str | None) -> str | None:
    """REVENUE — продажа, RETURN — возврат продажи, None — другое начисление."""
    t = norm(type_name)
    if t in REVENUE_NAMES:
        return REVENUE
    if t in RETURN_NAMES:
        return RETURN
    return None


def is_revenue(type_name: str | None) -> bool:
    return sale_kind(type_name) == REVENUE


def is_return(type_name: str | None) -> bool:
    return sale_kind(type_name) == RETURN

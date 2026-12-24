"""Какая строка начислений Ozon — продажа, а какая — возврат продажи. Одно правило для разбора отчёта, P&L, «Прибыли по
товарам», продаж по дням, налога, долгов поставщикам и реферальной программы.

Ozon переименовал строку продажи в отчёте по начислениям: раньше — «Выручка», с ноября 2026 — «Сумма реализации»
(решение владельца 03.12.2026: новые отчёты считаются по «Сумме реализации», старые с «Выручкой» — как раньше).
Возврат продажи в новом формате — «Возврат суммы реализации» (подтверждено отчётом владельца за 30.11–06.12.2026).

С 1 декабря 2026 Ozon не начисляет баллы за скидки (новость Ozon «С 1 декабря считаем услуги по-новому»): скидка
вычитается из вознаграждения, но не ниже 1 % от него, а излишек уменьшает остальные услуги — строка «Пересчёт стоимости
услуг». Сверено с тем же отчётом: важна дата начисления, а не заказа — с 01.12 баллов нет и по ноябрьским заказам.
"""
from datetime import date

from app.integrations.xlsx.common import norm

REVENUE, RETURN = "выручка", "возврат выручки"  # канонические виды (как назывались раньше)
REVENUE_NAMES = (REVENUE, "сумма реализации")
RETURN_NAMES = (RETURN, "возврат суммы реализации")
POINTS = "баллы за скидки"
COMMISSION_WORDS = ("вознаграждени",)  # вознаграждение за продажу, возврат вознаграждения
SERVICE_RECALC = "пересчет стоимости услуг"  # norm: ё → е
POINTS_END = date(2026, 12, 1)  # с начислений этого дня баллы — не доход продавца (решение владельца 24.12.2026)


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


def is_points(type_name: str | None) -> bool:
    return norm(type_name) == POINTS


def is_commission(type_name: str | None) -> bool:
    """«Вознаграждение за продажу» и «Возврат вознаграждения»."""
    return any(w in norm(type_name) for w in COMMISSION_WORDS)


def is_late_points(type_name: str | None, day: date | None) -> bool:
    """Баллы, начисленные с 01.12.2026: для налога — часть расчёта услуг Ozon, а не доход. Даты нет — как раньше."""
    return day is not None and day >= POINTS_END and is_points(type_name)


def is_service_recalc(type_name: str | None) -> bool:
    return norm(type_name) == SERVICE_RECALC

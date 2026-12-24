"""Полная цена продаж и реальная комиссия Ozon (решение владельца 24.12.2026). Чистый модуль — без БД и HTTP.

Ozon считает комиссию от полной цены — той, что назначил продавец («Цена продавца», в новом отчёте — «Предельная цена»), а
«Выручка» — сколько заплатил покупатель после скидки Ozon. Поэтому комиссия 47 % от цены выглядела как 92 % от выручки:
траты в P&L считаются от полной цены, прибыль и маржа — по-прежнему от выручки.

Реальная комиссия — удержано за проданное минус то, что Ozon вернул за свою скидку: до 01.12.2026 — «Баллы за скидки»,
с 01.12 скидка вычтена из самой комиссии, а не поместившееся в неё приходит строкой «Пересчёт стоимости услуг».
Только продажи: строки возвратов (обратный знак — возврат комиссии и баллов) не участвуют, их Ozon проводит в другие дни.
"""
from dataclasses import dataclass
from decimal import Decimal

from app.engine import accrual_types
from app.schemas.report import OzonPrice

ZERO = Decimal(0)
CENT = Decimal("0.01")


@dataclass
class Collector:
    """Складывает строки начислений: add() — по одной, result() — итог периода или отчёта."""

    full: Decimal = ZERO
    sales: int = 0
    missing: int = 0
    commission: Decimal = ZERO
    returned: Decimal = ZERO

    def add(self, type_name: str, amount: Decimal, price: Decimal | None = None, qty: int | None = None) -> None:
        """price — полная цена за штуку (только у продаж); неизвестна — берём, сколько заплатил покупатель."""
        if accrual_types.is_revenue(type_name):
            self.sales += 1
            if price is None:
                self.missing += 1
                self.full += amount
            else:
                self.full += price * (abs(qty) if qty else 1)
        elif amount < 0 and accrual_types.is_commission(type_name):
            self.commission += amount
        elif amount > 0 and (accrual_types.is_points(type_name) or accrual_types.is_service_recalc(type_name)):
            self.returned += amount

    def result(self) -> OzonPrice | None:
        """None — продаж нет или полная цена не известна ни у одной: проценты остаются от выручки."""
        if self.sales == self.missing or self.full <= 0:
            return None
        return OzonPrice(full=self.full.quantize(CENT), sales=self.sales, missing=self.missing,
                         commission=self.commission.quantize(CENT), returned=self.returned.quantize(CENT))

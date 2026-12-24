"""Ozon с 01.12.2026 без баллов за скидки (решение владельца 24.12.2026): для налога баллы — не доход с начислений этого
дня, «Пересчёт стоимости услуг» уменьшает удержания Ozon; до 01.12.2026 — ничего не меняется. Цифры — пример Ozon из
новости «С 1 декабря считаем услуги по-новому»: предельная цена 4 000 ₽, ставка 52 %, скидка покупателю 60 %."""
from datetime import date
from decimal import Decimal

from app.engine import accrual_types as at
from app.engine.tax import Profile, compute_tax, report_tax_input, split_accruals
from app.integrations.xlsx import MappingCostProvider, parse_report
from tests.test_report_pnl import XLSX_TYPE, auth, set_profile
from tests.test_xlsx_reports import xlsx

D = Decimal
HEADER = ["ID начисления", "Дата начисления", "Тип начисления", "Артикул", "SKU", "Название товара", "Количество",
          "Сумма итого, руб."]


def sale(day: str, number: str, *amounts: tuple[str, float]) -> list[list]:
    return [[number, day, type_, "A-1", "111", "Товар", 1, amount] for type_, amount in amounts]


# 4 000 ₽ со скидкой 60 %: покупатель заплатил 1 600 ₽, продавцу до логистики — 4 000 × (100 − 52) % = 1 920 ₽
OLD = (("Сумма реализации", 1600), ("Баллы за скидки", 2400), ("Вознаграждение за продажу", -2080), ("Логистика", -500))
# вознаграждение — минимум 4 000 × 52 % × 1 % = 20,80 ₽; излишек скидки — в счёт остальных услуг
NEW = (("Сумма реализации", 1600), ("Вознаграждение за продажу", -20.80), ("Пересчёт стоимости услуг", 340.80),
       ("Логистика", -500))


def report(*rows: list[list], period="30.11.2026-06.12.2026"):
    table = [[f"Период: {period}"], HEADER, *(r for block in rows for r in block)]
    return parse_report(xlsx(("Начисления", table)), MappingCostProvider({"A-1": D(500)}))


def test_names():
    assert at.is_service_recalc("Пересчёт стоимости услуг") and at.is_service_recalc("Пересчет  стоимости услуг")
    assert at.is_late_points("Баллы за скидки", date(2026, 12, 1))
    assert not at.is_late_points("Баллы за скидки", date(2026, 11, 30)) and not at.is_late_points("Баллы за скидки", None)
    assert not at.is_late_points("Сумма реализации", date(2026, 12, 1))


def test_december_income_is_what_buyer_paid():
    before = report(sale("30.11.2026", "1", *OLD), period="24.11.2026-30.11.2026")
    after = report(sale("01.12.2026", "2", *NEW), period="01.12.2026-06.12.2026")
    assert before.auto_total == after.auto_total == D("1420.00")  # «доход от продаж останется прежним» — слова Ozon
    # ноябрь — как раньше: баллы в доходе; декабрь — только цена покупателя, пересчёт — меньше удержаний
    assert split_accruals(before.by_type, before.late_points) == (D(4000), D(2580))
    assert split_accruals(after.by_type, after.late_points) == (D(1600), D(180))
    usn = Profile("usn_income", "ip")
    assert compute_tax(usn, report_tax_input(before, D(500)), date(2026, 11, 24)).tax == D("240.00")
    assert compute_tax(usn, report_tax_input(after, D(500)), date(2026, 12, 1)).tax == D("96.00")
    assert "баллы" in report_tax_input(before, D(500)).income_note
    assert "баллы" not in report_tax_input(after, D(500)).income_note


def test_week_of_transition_splits_by_accrual_day():
    """В одном отчёте 30 ноября — по-старому, с 1 декабря — по-новому; доход − удержания = сколько пришло."""
    d = report(sale("30.11.2026", "1", *OLD), sale("01.12.2026", "2", *NEW),
               sale("02.12.2026", "3", ("Баллы за скидки", 100)),  # баллы позже 1 декабря (исправление) — не доход
               sale("03.12.2026", "4", ("Пересчёт стоимости услуг", -340.80)))  # возврат: пересчёт обратно
    assert d.late_points == D("100.00")
    income, expenses = split_accruals(d.by_type, d.late_points)
    assert income == D(4000) + D(1600)
    assert income - expenses == d.auto_total == D("2599.20")


async def test_report_and_period_give_same_tax(client, tokens):
    """Отчёт и P&L за те же дни считают налог одинаково; прибыль до налога от правила не зависит."""
    await set_profile(client, tokens, {"regime": "usn_income", "legal_form": "ip"})
    table = [["Период: 30.11.2026-06.12.2026"], HEADER, *sale("30.11.2026", "1", *OLD), *sale("01.12.2026", "2", *NEW),
             *sale("02.12.2026", "3", ("Баллы за скидки", 100))]
    r = await client.post("/api/v1/reports/upload", headers=auth(tokens),
                          files={"file": ("dec.xlsx", xlsx(("Начисления", table)), XLSX_TYPE)})
    assert r.status_code == 201, r.text
    own = r.json()["pnl"]
    period = (await client.get("/api/v1/pnl", params={"date_from": "2026-11-30", "date_to": "2026-12-06"},
                               headers=auth(tokens))).json()["pnl"]
    assert own["tax"] == period["tax"] == "336.00"  # 6 % от 4 000 + 1 600
    assert own["profit_before_tax"] == period["profit_before_tax"] == "2940.00"

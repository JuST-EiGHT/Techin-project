"""«Отчёт по начислениям» Ozon (Финансы → Отчёт по начислениям).

Одна плоская таблица: каждая строка — одна операция («Выручка», «Логистика», «Баллы за скидки» …).
  auto_total   — сумма колонки «Сумма итого» по всем операциям (строкам с типом начисления; строки
                 без типа — ручные пометки под таблицей — не учитываются, о них предупреждение);
  revenue_base — сумма строк «Выручка»;
  cost_sales   — себестоимость × количество, только по строкам «Выручка».
"""
from collections.abc import Sequence
from decimal import Decimal

from app.engine import accrual_types, ozon_price
from app.integrations.xlsx.common import (
    ReportParseError,
    Row,
    cell,
    cell_text,
    extract_period,
    is_empty_row,
    limit_warnings,
    norm,
    parse_date,
    parse_number,
    parse_qty,
)
from app.integrations.xlsx.costs import CostProvider
from app.integrations.xlsx.detector import Detection
from app.integrations.xlsx.parsers.base import AccrualLine, ParsedReport, SalesLedger, money
from app.schemas.report import NormalizedReportData

PRICE_TITLES = ("цена продавца", "предельная цена")  # полная цена за штуку, до скидки Ozon: старый и новый формат
COL_ALIASES: dict[str, tuple[str, ...]] = {
    "type": ("тип начислен",),
    "sum": ("сумма итого", "итого, руб", "сумма, руб"),
    "art": ("артикул",),
    "sku": ("sku", "скю"),
    "name": ("название товара", "наименование товара", "название", "наименование"),
    "qty": ("количество", "кол-во", "кол во"),
    "date": ("дата начислен",),
    "id": ("id начислен", "номер начислен"),
    "price": PRICE_TITLES,
}
REQUIRED = {"type": "Тип начисления", "sum": "Сумма итого, руб."}


def find_column(header: Row, aliases: Sequence[str]) -> int | None:
    """Первая колонка, заголовок которой содержит любой из вариантов названия."""
    for j, value in enumerate(header):
        text = norm(value)
        if text and any(a in text for a in aliases):
            return j
    return None


def column_map(header: Row) -> dict[str, int]:
    found = {name: find_column(header, aliases) for name, aliases in COL_ALIASES.items()}
    return {name: idx for name, idx in found.items() if idx is not None}


def raw_price(raw: dict | None) -> Decimal | None:
    """Полная цена за штуку из сохранённой строки отчёта («заголовок: значение») — для отчётов, загруженных раньше."""
    for title, value in (raw or {}).items():
        if any(a in norm(title) for a in PRICE_TITLES):
            return known_price(parse_number(value))
    return None


def known_price(price: Decimal | None) -> Decimal | None:
    return price if price is not None and price > 0 else None


def _to_int(value) -> int | None:
    number = parse_number(value)
    return int(number) if number is not None and number == number.to_integral_value() else None


def parse_accrual(rows: Sequence[Row], detection: Detection, costs: CostProvider) -> ParsedReport:
    header_idx = detection.header_idx
    header = rows[header_idx]
    cols = column_map(header)
    titles = [(j, cell_text(v)) for j, v in enumerate(header) if cell_text(v)]
    for key, title in REQUIRED.items():
        if key not in cols:
            raise ReportParseError(
                f"Не найдена обязательная колонка «{title}» в отчёте по начислениям "
                f"(лист «{detection.sheet_name}», строка заголовков {header_idx + 1}). "
                "Проверьте, что загружен «Отчёт по начислениям» Ozon."
            )
    period, start, end = extract_period(rows[:header_idx])

    warnings: list[str] = []
    ledger = SalesLedger(costs)
    auto_total = Decimal(0)
    revenue_base = Decimal(0)
    late_points = Decimal(0)
    prices = ozon_price.Collector()
    by_type: dict[str, Decimal] = {}
    untyped_rows, untyped_total = 0, Decimal(0)
    lines: list[AccrualLine] = []

    for i in range(header_idx + 1, len(rows)):
        row = rows[i]
        if is_empty_row(row):
            continue
        where = f" (строка {i + 1})"
        type_raw = cell_text(cell(row, cols["type"]))
        if not type_raw:
            # у каждой операции Ozon есть тип; строка без типа — итоги или пометки, дописанные вручную
            untyped = parse_number(cell(row, cols["sum"]))
            if untyped is not None:
                untyped_rows += 1
                untyped_total += untyped
            continue
        parsed = parse_number(cell(row, cols["sum"]), warnings, "Сумма итого", where)
        amount = parsed or Decimal(0)
        auto_total += amount
        by_type[type_raw] = by_type.get(type_raw, Decimal(0)) + amount
        if accrual_types.is_late_points(type_raw, parse_date(cell(row, cols.get("date")))):
            late_points += amount
        prices.add(type_raw, amount, known_price(parse_number(cell(row, cols.get("price")))),
                   _to_int(cell(row, cols.get("qty"))))
        if parsed is not None:  # пустая или нечитаемая сумма — не операция с суммой 0
            lines.append(AccrualLine(
                row_no=i + 1,
                accrual_date=parse_date(cell(row, cols.get("date"))),
                type_name=type_raw,
                posting_number=cell_text(cell(row, cols.get("id"))),
                offer_id=cell_text(cell(row, cols.get("art"))),
                sku=_to_int(cell(row, cols.get("sku"))),
                quantity=_to_int(cell(row, cols.get("qty"))),
                amount=parsed,
                raw={title: text for j, title in titles if (text := cell_text(cell(row, j)))},
            ))
        if not accrual_types.is_revenue(type_raw):  # «Выручка», в новом формате — «Сумма реализации»
            continue
        revenue_base += amount
        ledger.add(
            article=cell_text(cell(row, cols.get("art"))),
            sku=cell_text(cell(row, cols.get("sku"))),
            name=cell_text(cell(row, cols.get("name"))),
            qty=parse_qty(cell(row, cols.get("qty")), warnings, where),
            revenue=amount,
        )

    if not by_type:
        raise ReportParseError(
            f"Таблица найдена, но строк с данными нет (лист «{detection.sheet_name}», строка заголовков "
            f"{header_idx + 1}). Проверьте, что в отчёте есть данные за выбранный период."
        )
    if untyped_rows:
        warnings.append(
            f"Строк без «Типа начисления» не учтено: {untyped_rows} (на сумму {money(untyped_total)} ₽). "
            "Это не операции Ozon — похоже на итоги или пометки, добавленные в файл вручную."
        )
    if ledger.rows == 0:
        warnings.append("В отчёте нет строк «Сумма реализации» («Выручка» в старых отчётах) — продаж за период нет, "
                        "маржу посчитать нельзя.")
    warnings.extend(ledger.warnings("«Сумма реализации»"))

    data = NormalizedReportData(
        report_type="accrual",
        period=period,
        period_start=start,
        period_end=end,
        auto_total=money(auto_total),
        revenue_base=money(revenue_base),
        cost_sales=money(ledger.cost_sales),
        by_type={k: money(v) for k, v in by_type.items()},
        late_points=money(late_points),
        ozon_price=prices.result(),
        by_article=ledger.by_article(),
        missing_cost=ledger.missing_cost(),
        warnings=limit_warnings(warnings),
        sheet_name=detection.sheet_name,
        header_row=header_idx + 1,
        rows_count=ledger.rows,
    )
    return ParsedReport(data, lines)

"""Отчёты Ozon «Внешний трафик» (шаг 11.3, в составе 11.8): «по источникам трафика» и «по заказам» (листы «Отчет по
товарам» и «Детализация по заказам»). Таблицы и колонки — по заголовкам (правило 4), номера листов и колонок не важны.

Образцы владельца (17.11 и 28.11.2026, «Go Excelize»): размер листа в файле неверный (читает `Workbook` с
`reset_dimensions`), дата — текст `ГГГГ-ММ-ДД`, числа — целые, пустая метка — `''`, длительность — `чч:мм:сс`, SKU и
название — одной ячейкой `1234567890/Название`, номер заказа частично скрыт: `****4821-0137`. Колонки сумм «…предельную
цену, руб.» и «…предельную цену без акций, руб.» стоят в двух отчётах в разном порядке: «без акций» узнаём первым —
«предельную цену» входит в его название. Период отчёта есть только в имени файла (`…_01.01.2026-28.11.2026.xlsx`).
"""
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.integrations.xlsx.common import (
    ReportParseError,
    Workbook,
    cell,
    cell_text,
    is_empty_row,
    norm,
    parse_date,
    parse_number,
)

SOURCES, ORDERS = "sources", "orders"  # вид отчёта
SESSION, WINDOW = "session", "window"  # заказ в рамках сессии или в окне атрибуции (30 дней)
MAX_HEADER_SCAN = 30
_PERIOD = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})\s*-\s*(\d{2})\.(\d{2})\.(\d{4})")
_DURATION = re.compile(r"^(\d+):(\d{2}):(\d{2})$")
_SKU_NAME = re.compile(r"^\s*(\d{3,20})\s*/\s*(.*)$")


# ── колонки: ключ → как узнать заголовок (нормализованный текст) ──
def _eq(text: str):
    return lambda h: h == text


def _has(*parts: str, without: tuple[str, ...] = ()):
    return lambda h: all(p in h for p in parts) and not any(w in h for w in without)


COMMON = {
    "source_medium": _eq("source/medium"), "campaign": _eq("campaign"), "content": _eq("content"), "term": _eq("term"),
}
SOURCE_COLS = {
    "day": _eq("дата"), **COMMON, "page_type": _has("тип продвигаемой страницы"), "sessions": _eq("сессии"),
    "card_views": _has("посещения карточки"), "cart": _has("добавления в корзину"),
    "favorites": _has("добавления в избранное"), "bounces": _has("сессии без взаимодейств"),
    "duration": _has("средняя длительность сессии"),
    "session_qty": _has("заказано товаров в рамках сессии"),
    "session_sum_no_promo": _has("в рамках сессии", "предельную цену без акций"),
    "session_sum": _has("в рамках сессии", "предельную цену", without=("без акций",)),
    "window_qty": _has("заказано товаров в рамках окна атрибуции"),
    "window_sum_no_promo": _has("в рамках окна атрибуции", "предельную цену без акций"),
    "window_sum": _has("в рамках окна атрибуции", "предельную цену", without=("без акций",)),
}
PRODUCT_COLS = {
    "day": _eq("дата заказа"), "sku_name": _has("sku / название"), **COMMON,
    "session_qty": SOURCE_COLS["session_qty"], "session_sum_no_promo": SOURCE_COLS["session_sum_no_promo"],
    "session_sum": SOURCE_COLS["session_sum"], "window_qty": SOURCE_COLS["window_qty"],
    "window_sum_no_promo": SOURCE_COLS["window_sum_no_promo"], "window_sum": SOURCE_COLS["window_sum"],
}
DETAIL_COLS = {
    "day": _eq("дата заказа"), "sku_name": _has("sku / название"), **COMMON,
    "qty": _has("заказано товаров, шт"), "sum_no_promo": _has("заказано на сумму", "предельную цену без акций"),
    "sum": _has("заказано на сумму", "предельную цену", without=("без акций",)), "order_type": _eq("тип заказа"),
    "order_number": _eq("номер заказа"),
}
REQUIRED = {
    "sources": ("day", "source_medium", "campaign", "content", "sessions"),
    "products": ("day", "sku_name", "campaign", "content", "session_qty", "window_qty"),
    "detail": ("day", "sku_name", "campaign", "content", "qty", "order_type", "order_number"),
}


@dataclass(frozen=True)
class SourceRow:
    day: date
    source: str
    medium: str
    campaign: str
    content: str
    term: str
    page_type: str
    sessions: int | None
    card_views: int | None
    cart: int | None
    favorites: int | None
    bounces: int | None
    duration_s: int | None
    session_qty: int | None
    session_sum: Decimal | None
    session_sum_no_promo: Decimal | None
    window_qty: int | None
    window_sum: Decimal | None
    window_sum_no_promo: Decimal | None


@dataclass(frozen=True)
class OrderRow:
    """Заказ (строка «Детализации») или итог по товару за день (лист «Отчет по товарам», когда детализации нет)."""

    day: date
    sku: int | None
    product_name: str
    source: str
    medium: str
    campaign: str
    content: str
    term: str
    kind: str  # session | window
    qty: int
    amount: Decimal | None  # «по предельной цене»
    amount_no_promo: Decimal | None  # «по предельной цене без акций»
    order_number: str | None  # как в отчёте — частично скрыт: ****4821-0137; у итогов по товару — нет


@dataclass
class ParsedTraffic:
    kind: str  # sources | orders
    period_start: date | None
    period_end: date | None
    period_from_name: bool
    sources: list[SourceRow] = field(default_factory=list)
    orders: list[OrderRow] = field(default_factory=list)
    has_detail: bool = False  # у отчёта по заказам есть лист «Детализация по заказам» (номера заказов)
    warnings: list[str] = field(default_factory=list)


def period_from_filename(name: str | None) -> tuple[date, date] | None:
    m = _PERIOD.search(name or "")
    if not m:
        return None
    d1, m1, y1, d2, m2, y2 = (int(g) for g in m.groups())
    try:
        return date(y1, m1, d1), date(y2, m2, d2)
    except ValueError:
        return None


def split_labels(source_medium: Any) -> tuple[str, str]:
    """`inst/description` → (inst, description): делим по первой «/»."""
    text = cell_text(source_medium)
    if "/" not in text:
        return text, ""
    s, m = text.split("/", 1)
    return s.strip(), m.strip()


def split_sku_name(value: Any) -> tuple[int | None, str]:
    """`1234567890/Название товара …` → (1234567890, название)."""
    text = cell_text(value)
    m = _SKU_NAME.match(text)
    if not m:
        return None, text
    return int(m.group(1)), m.group(2).strip()


def duration_seconds(value: Any) -> int | None:
    m = _DURATION.match(cell_text(value))
    if not m:
        return None
    h, mi, s = (int(g) for g in m.groups())
    return h * 3600 + mi * 60 + s


def _find_header(rows: Sequence[Sequence[Any]], cols: dict) -> tuple[int, dict[str, int]] | None:
    for i, row in enumerate(rows[:MAX_HEADER_SCAN]):
        heads = [norm(v) for v in row]
        found: dict[str, int] = {}
        for key, test in cols.items():
            for j, h in enumerate(heads):
                if h and j not in found.values() and test(h):
                    found[key] = j
                    break
        if len(found) >= 4:
            return i, found
    return None


def _match(rows, cols, required) -> tuple[int, dict[str, int]] | None:
    hit = _find_header(rows, cols)
    if hit and all(k in hit[1] for k in required):
        return hit
    return None


def _int(row, idx, warnings, title, where) -> int | None:
    v = parse_number(cell(row, idx), warnings, title, where)
    return None if v is None else int(v)


def _money(row, idx, warnings, title, where) -> Decimal | None:
    return parse_number(cell(row, idx), warnings, title, where)


def _text(row, idx) -> str:
    return cell_text(cell(row, idx))


def detect(sheets: dict[str, list[tuple]]) -> str | None:
    """Вид отчёта по заголовкам листов: «по источникам трафика» или «по заказам»; не наш — None."""
    for rows in sheets.values():
        if _match(rows, DETAIL_COLS, REQUIRED["detail"]) or _match(rows, PRODUCT_COLS, REQUIRED["products"]):
            return ORDERS
    for rows in sheets.values():
        if _match(rows, SOURCE_COLS, REQUIRED["sources"]):
            return SOURCES
    return None


def parse(content: bytes, filename: str | None = None) -> ParsedTraffic:
    """Разобрать файл отчёта «Внешний трафик». Ошибки — ReportParseError с текстом для пользователя; строки, которые не
    удалось прочитать, — предупреждения с номером строки (остальные строки разбираются)."""
    with Workbook(content) as wb:
        if not wb.sheet_names:
            raise ReportParseError("В файле нет ни одного листа.")
        sheets = {name: wb.rows(name) for name in wb.sheet_names}
    kind = detect({k: v[:MAX_HEADER_SCAN] for k, v in sheets.items()})
    if kind is None:
        raise ReportParseError(
            "Это не отчёт Ozon «Внешний трафик». Скачайте в кабинете Ozon: Продвижение → Внешний трафик → Отчёты — "
            "«по источникам трафика» или «по заказам». Листы в файле: " + ", ".join(sheets) + ".")
    period = period_from_filename(filename)
    out = ParsedTraffic(kind, period[0] if period else None, period[1] if period else None, period is not None)
    if kind == SOURCES:
        for rows in sheets.values():
            if hit := _match(rows, SOURCE_COLS, REQUIRED["sources"]):
                _sources(rows, *hit, out)
                break
    else:
        detail = next(((rows, hit) for rows in sheets.values() if (hit := _match(rows, DETAIL_COLS, REQUIRED["detail"]))),
                      None)
        if detail:
            out.has_detail = True
            _detail(detail[0], *detail[1], out)
        else:
            products = next(((rows, hit) for rows in sheets.values()
                             if (hit := _match(rows, PRODUCT_COLS, REQUIRED["products"]))), None)
            if products:
                _products(products[0], *products[1], out)
    days = [r.day for r in (out.sources or out.orders)]
    if not out.period_from_name and days:
        out.period_start, out.period_end = min(days), max(days)
    return out


def _labels(row, c) -> tuple[str, str, str, str, str]:
    source, medium = split_labels(cell(row, c.get("source_medium")))
    return source, medium, _text(row, c.get("campaign")), _text(row, c.get("content")), _text(row, c.get("term"))


def _day(row, c, n, out) -> date | None:
    d = parse_date(cell(row, c["day"]))
    if d is None:
        out.warnings.append(f"Строка {n}: не прочитать дату «{_text(row, c['day'])}» — строка пропущена.")
    return d


def _sources(rows, header: int, c: dict[str, int], out: ParsedTraffic) -> None:
    w = out.warnings
    for i, row in enumerate(rows[header + 1:], start=header + 2):
        if is_empty_row(row):
            continue
        d = _day(row, c, i, out)
        if d is None:
            continue
        where = f" (строка {i})"
        out.sources.append(SourceRow(
            d, *_labels(row, c), _text(row, c.get("page_type")),
            _int(row, c.get("sessions"), w, "Сессии", where), _int(row, c.get("card_views"), w, "Посещения", where),
            _int(row, c.get("cart"), w, "Корзина", where), _int(row, c.get("favorites"), w, "Избранное", where),
            _int(row, c.get("bounces"), w, "Без взаимодействий", where), duration_seconds(cell(row, c.get("duration"))),
            _int(row, c.get("session_qty"), w, "Заказано в сессии", where),
            _money(row, c.get("session_sum"), w, "Сумма в сессии", where),
            _money(row, c.get("session_sum_no_promo"), w, "Сумма в сессии без акций", where),
            _int(row, c.get("window_qty"), w, "Заказано в окне", where),
            _money(row, c.get("window_sum"), w, "Сумма в окне", where),
            _money(row, c.get("window_sum_no_promo"), w, "Сумма в окне без акций", where),
        ))


def _detail(rows, header: int, c: dict[str, int], out: ParsedTraffic) -> None:
    w = out.warnings
    for i, row in enumerate(rows[header + 1:], start=header + 2):
        if is_empty_row(row):
            continue
        d = _day(row, c, i, out)
        if d is None:
            continue
        sku, name = split_sku_name(cell(row, c["sku_name"]))
        kind_text = norm(cell(row, c["order_type"]))
        kind = SESSION if "сесси" in kind_text else WINDOW if "окн" in kind_text else None
        if kind is None:
            w.append(f"Строка {i}: тип заказа «{_text(row, c['order_type'])}» не узнан — считаем «в окне атрибуции».")
            kind = WINDOW
        where = f" (строка {i})"
        out.orders.append(OrderRow(
            d, sku, name, *_labels(row, c), kind, _int(row, c["qty"], w, "Заказано", where) or 0,
            _money(row, c.get("sum"), w, "Сумма", where), _money(row, c.get("sum_no_promo"), w, "Сумма без акций", where),
            _text(row, c["order_number"]) or None,
        ))


def _products(rows, header: int, c: dict[str, int], out: ParsedTraffic) -> None:
    """Без «Детализации» — итоги по товару за день: в сессии и в окне — отдельными строками, без номеров заказов."""
    w = out.warnings
    for i, row in enumerate(rows[header + 1:], start=header + 2):
        if is_empty_row(row):
            continue
        d = _day(row, c, i, out)
        if d is None:
            continue
        sku, name = split_sku_name(cell(row, c["sku_name"]))
        where = f" (строка {i})"
        for kind, q, s, sn in ((SESSION, "session_qty", "session_sum", "session_sum_no_promo"),
                               (WINDOW, "window_qty", "window_sum", "window_sum_no_promo")):
            qty = _int(row, c.get(q), w, "Заказано", where) or 0
            if qty:
                out.orders.append(OrderRow(d, sku, name, *_labels(row, c), kind, qty, _money(row, c.get(s), w, "Сумма", where),
                                           _money(row, c.get(sn), w, "Сумма без акций", where), None))

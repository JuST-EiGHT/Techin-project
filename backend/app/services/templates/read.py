"""Чтение заполненного шаблона: XLSX или CSV, таблица ищется по заголовкам (правило 4).

Лист «Инструкция» и другие листы без нужных колонок не мешают. Формула без сохранённого
значения (файл собран программой, а не сохранён в Excel) отдаётся как FORMULA — строка получит
понятную ошибку, а не тихий пропуск.

Старый формат Excel (.xls, Excel 97–2003) — только там, где вызывающий его разрешил (`allow_xls`): пока это поставки
от поставщика (шаг 10.23a, программы поставщиков часто выгружают .xls). Остальные загрузки по-прежнему просят .xlsx.
"""

import csv
import io
from dataclasses import dataclass
from typing import Any

from openpyxl import load_workbook

from app.integrations.xlsx.common import ReportParseError, Workbook, cell, norm
from app.services.templates.spec import TemplateSpec
from app.services.templates.values import FORMULA, is_empty

HEADER_SCAN = 20  # заголовок ищем в первых строках листа
_XLS_SIGNATURE = b"\xd0\xcf\x11\xe0"
XLS_NOT_SUPPORTED = "Файл в старом формате Excel (.xls). Сохраните его как .xlsx или .csv и загрузите снова."
MAX_SHEET_ROWS = 100_000


class TemplateError(Exception):
    """Файл целиком не подходит. Текст — для пользователя."""


@dataclass
class TableRow:
    line: int  # строка файла, с 1 — как в Excel
    values: dict[str, Any]  # ключ колонки → значение ячейки (None — пусто, FORMULA — формула без значения)


@dataclass
class Table:
    format: str  # xlsx | xls | csv
    columns: list[str]  # ключи найденных колонок
    rows: list[TableRow]


def _columns(spec: TemplateSpec, header_row: list) -> dict[str, int]:
    """Ключ колонки → индекс. Каждая ячейка заголовка — не больше чем одной колонке."""
    header = [norm(v) for v in header_row]
    found: dict[str, int] = {}
    for column in spec.read_columns:
        best: tuple[int, int] | None = None
        for j, text in enumerate(header):
            if j in found.values():
                continue
            priority = column.matches(text)
            if priority is not None and (best is None or priority < best[0]):
                best = (priority, j)
        if best is not None:
            found[column.key] = best[1]
    return found


def _has_required(spec: TemplateSpec, cols: dict[str, int]) -> bool:
    return all(any(key in cols for key in group) for group in spec.required)


def _header(spec: TemplateSpec, rows: list[list]) -> tuple[int, dict[str, int]] | None:
    for i, row in enumerate(rows[:HEADER_SCAN]):
        cols = _columns(spec, row)
        if _has_required(spec, cols):
            return i, cols
    return None


def _decode(content: bytes) -> str:
    if content[:2] in (b"\xff\xfe", b"\xfe\xff"):  # «Текст Юникод» из Excel — UTF-16 с табуляцией
        return content.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise TemplateError("Не удалось прочитать файл: нужен CSV в кодировке UTF-8 или Windows-1251, или XLSX.")


def _csv_rows(content: bytes) -> list[list]:
    text = _decode(content)
    first = text.splitlines()[0] if text else ""
    delimiter = max((";", "\t", ","), key=first.count)
    return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _formula_rows(content: bytes, sheet: str) -> list[tuple]:
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=False)
    try:
        return list(wb[sheet].iter_rows(values_only=True))
    finally:
        wb.close()


def _xlsx_table(spec: TemplateSpec, content: bytes) -> tuple[list[list], int, dict[str, int], list[tuple]]:
    try:
        with Workbook(content) as wb:
            if not wb.sheet_names:
                raise TemplateError("В файле нет листов.")
            for sheet in wb.sheet_names:  # первый лист, где нашлась таблица
                rows = [list(r) for r in wb.rows(sheet)]
                if found := _header(spec, rows):
                    return rows, found[0], found[1], _formula_rows(content, sheet)
    except ReportParseError as exc:
        raise TemplateError(str(exc)) from exc
    raise TemplateError(spec.missing_columns)


def is_xls(content: bytes, filename: str) -> bool:
    return content[:4] == _XLS_SIGNATURE or filename.lower().endswith(".xls")


def _xls_value(c, datemode: int) -> Any:
    import xlrd

    if c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if c.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate.xldate_as_datetime(c.value, datemode)
        except (ValueError, OverflowError, xlrd.xldate.XLDateError):
            return c.value
    if c.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(c.value)
    if c.ctype == xlrd.XL_CELL_ERROR:
        return None
    if isinstance(c.value, str):
        return c.value.strip() or None
    return c.value


def xls_sheets(content: bytes) -> list[tuple[str, list[list]]]:
    """Листы книги .xls: (название, строки значений). Даты — datetime, пустые — None, формулы — посчитанные значения."""
    import xlrd  # только для .xls — не грузим, пока такой файл не пришёл

    try:
        book = xlrd.open_workbook(file_contents=content, on_demand=True)
    except Exception as exc:  # xlrd бросает разное на битых файлах
        raise TemplateError(
            "Не удалось открыть файл Excel (.xls): он повреждён или это другой формат. Откройте его в Excel, сохраните "
            "как .xlsx и загрузите снова."
        ) from exc
    try:
        out = []
        for i in range(book.nsheets):
            sheet = book.sheet_by_index(i)
            if sheet.nrows > MAX_SHEET_ROWS:
                raise TemplateError(f"На листе «{sheet.name}» больше {MAX_SHEET_ROWS} строк — разбейте файл на части.")
            out.append((sheet.name, [[_xls_value(c, book.datemode) for c in sheet.row(r)] for r in range(sheet.nrows)]))
        return out
    finally:
        book.release_resources()


def sheet_rows(content: bytes, filename: str, allow_xls: bool = False) -> list[list[list]]:
    """Все листы файла строками значений — для документов, у которых таблица не с первой строки (шапка над ней)."""
    if is_xls(content, filename):
        if not allow_xls:
            raise TemplateError(XLS_NOT_SUPPORTED)
        return [rows for _name, rows in xls_sheets(content)]
    if content[:2] == b"PK" or filename.lower().endswith(".xlsx"):
        try:
            with Workbook(content) as wb:
                return [[list(r) for r in wb.rows(sheet)] for sheet in wb.sheet_names]
        except ReportParseError as exc:
            raise TemplateError(str(exc)) from exc
    return [_csv_rows(content)]


def _xls_table(spec: TemplateSpec, content: bytes) -> tuple[list[list], int, dict[str, int]]:
    for _name, rows in xls_sheets(content):  # первый лист, где нашлась таблица
        if found := _header(spec, rows):
            return rows, found[0], found[1]
    raise TemplateError(spec.missing_columns)


def read_table(spec: TemplateSpec, content: bytes, filename: str, max_rows: int, allow_xls: bool = False) -> Table:
    name = filename.lower()
    formulas: list[tuple] = []
    if is_xls(content, filename):
        if not allow_xls:
            raise TemplateError(XLS_NOT_SUPPORTED)
        fmt = "xls"
        rows, header_idx, cols = _xls_table(spec, content)
    elif content[:2] == b"PK" or name.endswith(".xlsx"):
        fmt = "xlsx"
        rows, header_idx, cols, formulas = _xlsx_table(spec, content)
    else:
        fmt = "csv"
        rows = _csv_rows(content)
        found = _header(spec, rows)
        if found is None:
            raise TemplateError(spec.missing_columns)
        header_idx, cols = found

    out: list[TableRow] = []
    for i in range(header_idx + 1, len(rows)):
        values = {key: cell(rows[i], j) for key, j in cols.items()}
        if formulas:
            for key, j in cols.items():
                f = cell(formulas[i], j) if i < len(formulas) else None
                if values[key] is None and isinstance(f, str) and f.startswith("="):
                    values[key] = FORMULA
        if all(is_empty(v) for v in values.values()):
            continue
        if len(out) >= max_rows:
            raise TemplateError(f"В файле больше {max_rows} строк — разбейте его на части.")
        out.append(TableRow(line=i + 1, values=values))
    return Table(format=fmt, columns=list(cols), rows=out)

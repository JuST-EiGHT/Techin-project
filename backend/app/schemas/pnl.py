"""P&L за период (шаг 3.2): ответы /api/v1/pnl, /pnl/by-day, /pnl/periods; строки P&L с расходами бизнеса — 10.22."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from app.schemas.report import MissingCost, OzonPrice, PnLOut

Source = Literal["auto", "xlsx", "api"]
DataSource = Literal["xlsx", "api", "mixed", "none"]


class DateRange(BaseModel):
    date_from: date
    date_to: date


class Coverage(BaseModel):
    """Откуда взяты дни периода. Нет данных за день — пропуск, а не 0."""

    days_total: int
    xlsx_days: int
    api_days: int
    missing_days: int
    missing: list[DateRange]


class PeriodReport(BaseModel):
    """Отчёт XLSX, строки которого вошли в период."""

    id: uuid.UUID
    period: str
    period_start: date
    period_end: date
    manual_total_applied: bool  # его ручная сумма «сколько пришло» учтена


class BusinessCategory(BaseModel):
    """Статья расходов бизнеса: потрачено за период (возвраты денег по статье его уменьшают); подстатьи — внутри."""

    id: uuid.UUID
    name: str
    amount: Decimal
    children: list["BusinessCategory"] = []


class BusinessLeftOut(BaseModel):
    id: uuid.UUID
    name: str
    amount: Decimal


class Uncategorized(BaseModel):
    count: int
    amount: Decimal


class BusinessExpenses(BaseModel):
    """Прочие расходы бизнеса за период — операции по статьям «в P&L» (10.19). Что не вошло — excluded и uncategorized."""

    total: Decimal
    operations: int
    categories: list[BusinessCategory]
    excluded: list[BusinessLeftOut]  # расходы по статьям без отметки «в P&L»: закупка, налоги, кредиты …
    uncategorized: Uncategorized  # расходы без статьи — в P&L не вошли


class StatementType(BaseModel):
    name: str
    amount: Decimal
    pct: Decimal | None


class StatementRow(BaseModel):
    key: str  # revenue, returns, adjustments, commission, logistics, storage, ads, other, manual, ozon_total, cost,
    # profit_ozon, business, profit_before_tax, tax, vat, net
    title: str
    amount: Decimal | None  # + доход, − расход; null — не посчитать (налог не задан)
    kind: Literal["line", "subtotal", "total"]
    pct: Decimal | None  # % от полной цены продаж (неизвестна — от выручки); прибыль — всегда от выручки
    types: list[StatementType]  # статьи начислений Ozon в строке
    categories: list[BusinessCategory]  # статьи расходов бизнеса


class Statement(BaseModel):
    """P&L как отчёт о прибылях и убытках: строки сверху вниз и итоги."""

    rows: list[StatementRow]
    revenue: Decimal
    profit_ozon: Decimal  # прибыль от продаж на Ozon до налога — P&L 3.1
    business: Decimal | None  # расходы бизнеса; null — не учитываются (планирование выключено)
    profit_before_tax: Decimal  # с расходами бизнеса
    tax: Decimal | None
    vat: Decimal | None
    net: Decimal | None  # чистая прибыль; null — налог не задан
    margin: Decimal | None  # рентабельность: чистая прибыль / выручка, %
    tax_title: str | None
    tax_lines: list[str]


class PeriodPnL(BaseModel):
    date_from: date
    date_to: date
    source: Source  # запрошенный
    data_source: DataSource  # использованный: xlsx, api, mixed — по дням из обоих, none — данных нет
    coverage: Coverage
    reports: list[PeriodReport]
    auto_total: Decimal | None  # сумма начислений за период; null — данных нет
    revenue_base: Decimal | None
    cost_sales: Decimal | None  # себестоимость проданного без НДС
    by_type: dict[str, Decimal]
    ozon_price: OzonPrice | None = None  # полная цена продаж — база процентов трат; null — неизвестна
    missing_cost: list[MissingCost]
    pnl: PnLOut | None  # null — данных нет
    warnings: list[str]
    calculated_at: datetime
    from_snapshot: bool  # из сохранённого итога закрытого месяца
    business: BusinessExpenses | None = None  # null — «Планирование» выключено: своих расходов в P&L нет
    statement: Statement | None = None  # null — данных Ozon за период нет


class DayPnL(BaseModel):
    """День периода; source = null — данных за день нет (все суммы null, а не 0)."""

    date: date
    source: Literal["xlsx", "api"] | None
    revenue: Decimal | None  # «Выручка»
    total: Decimal | None  # сумма начислений за день
    owed: Decimal | None  # себестоимость с НДС проданного в этот день
    profit_before_tax: Decimal | None


class PnLByDay(BaseModel):
    date_from: date
    date_to: date
    source: Source
    data_source: DataSource
    days: list[DayPnL]


class PeriodsReport(BaseModel):
    id: uuid.UUID
    report_type: Literal["accrual", "realization"]
    period: str
    period_start: date
    period_end: date


class SnapshotState(BaseModel):
    calculated_at: datetime
    stale: bool  # данные периода изменились — пересчитается при следующем запросе


class MonthCoverage(BaseModel):
    month: str  # ГГГГ-ММ
    date_from: date
    date_to: date
    closed: bool
    xlsx_days: int
    api_days: int
    missing_days: int
    snapshot: SnapshotState | None


class PnLPeriods(BaseModel):
    """За какие периоды есть данные: отчёты XLSX, дни из API, месяцы (новые сверху)."""

    reports: list[PeriodsReport]
    api: list[DateRange]
    first_day: date | None
    last_day: date | None
    months: list[MonthCoverage]


class PerUnit(BaseModel):
    """Юнит-экономика (шаг 3.7a): на 1 проданную штуку; *_pct — доля от средней цены, %."""

    price: Decimal  # средняя цена
    commission: Decimal
    commission_pct: Decimal | None
    logistics: Decimal
    logistics_pct: Decimal | None
    returns: Decimal = Decimal(0)  # возвраты и невыкупы (4.2a)
    returns_pct: Decimal | None = None
    ads: Decimal = Decimal(0)  # реклама и продвижение с артикулом (4.2a)
    ads_pct: Decimal | None = None
    storage: Decimal = Decimal(0)  # хранение (по отчёту о размещении — 4.2a)
    storage_pct: Decimal | None = None
    other: Decimal
    other_pct: Decimal | None
    total: Decimal  # начислено Ozon на штуку
    total_pct: Decimal | None
    cost: Decimal | None  # себестоимость штуки; null — не указана
    cost_pct: Decimal | None
    profit: Decimal | None  # прибыль до налога на штуку
    profit_pct: Decimal | None


class ProductRow(BaseModel):
    """Товар за период (шаг 3.4). Нет себестоимости — cost, profit, margin = null, а не 0."""

    offer_id: str
    name: str
    sku: str
    qty: int  # продано, шт. (строки «Выручка»)
    returned_qty: int
    not_bought: int = 0  # невыкуплено: обратная логистика без выручки (4.2a)
    buyout_pct: Decimal | None = None  # выкуп: продано / (продано + невыкуплено), %
    revenue: Decimal
    sales: Decimal = Decimal(0)  # «Продажи» Ozon: выручка + баллы за скидки + программы партнёров
    avg_price: Decimal | None
    commission: Decimal  # вознаграждение Ozon (+ его возврат)
    logistics: Decimal
    returns: Decimal = Decimal(0)  # обратная логистика, обработка возвратов, отмен и невыкупов (4.2a)
    ads: Decimal = Decimal(0)  # реклама и продвижение с артикулом: «Звёздные товары» и др. (4.2a)
    storage: Decimal = Decimal(0)  # хранение: доля строки магазина по отчёту Ozon о размещении (4.2a)
    storage_by_report: Decimal = Decimal(0)
    other: Decimal  # баллы за скидки, эквайринг, возвраты выручки и др.
    total: Decimal  # начислено Ozon по товару
    by_posting: Decimal  # из них отнесено к товару по номеру отправления
    cost: Decimal | None
    unit_cost: Decimal | None
    cost_missing: bool
    profit: Decimal | None  # до налога: начислено Ozon − себестоимость
    margin: Decimal | None  # % от выручки
    roi: Decimal | None = None  # рентабельность: прибыль / себестоимость, %
    by_type: dict[str, Decimal]
    per_unit: PerUnit | None = None  # штук не продано — null, а не 0


class ProductTotals(BaseModel):
    products: int
    qty: int
    revenue: Decimal
    commission: Decimal
    logistics: Decimal
    returns: Decimal = Decimal(0)
    ads: Decimal = Decimal(0)
    storage: Decimal = Decimal(0)
    other: Decimal
    total: Decimal
    sales: Decimal = Decimal(0)
    not_bought: int = 0
    returned_qty: int = 0
    cost: Decimal  # по товарам с себестоимостью
    profit: Decimal
    margin: Decimal | None
    missing_cost: int


class Unallocated(BaseModel):
    """Начисления без товара (реклама по кампаниям, подписки, страхование, хранение без отчёта о размещении,
    отправления с несколькими товарами)."""

    total: Decimal
    lines: int
    multi_product: Decimal
    by_type: dict[str, Decimal]
    by_group: dict[str, Decimal] = {}  # группа (ads, storage …) → сумма (4.2a)


class StorageNote(BaseModel):
    """Хранение за период (4.2a): поделено по отчёту Ozon о размещении и осталось без товара."""

    by_report: Decimal
    unallocated: Decimal
    has_report: bool


class ProductsPage(BaseModel):
    date_from: date
    date_to: date
    source: Source
    report_id: uuid.UUID | None
    data_source: DataSource
    coverage: Coverage
    cost_basis: Literal["with_vat", "without_vat"]  # без НДС — у плательщиков НДС с вычетом
    supplier_vat: Decimal
    items: list[ProductRow]
    total: int  # товаров после поиска
    limit: int
    offset: int
    totals: ProductTotals  # по всем товарам периода
    found: ProductTotals | None = None  # по найденным — когда поиск, быстрый фильтр, товары или категория (правка 16.11)
    unallocated: Unallocated
    storage: StorageNote | None = None
    period_total: Decimal  # все начисления периода = товары + не распределено
    period_by_type: dict[str, Decimal] = {}  # все начисления периода по статьям: удержания — первыми
    warnings: list[str]
    filter_counts: dict[str, int] = {}  # «Аналитика прибыльности» (10.9): all, loss, low_margin, no_cost
    low_margin: Decimal | None = None  # порог «низкой маржи», % (настройка 7.1)

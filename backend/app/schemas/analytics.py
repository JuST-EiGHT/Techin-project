"""Основа аналитики (шаг 10.3): показатели по дням, неделям и месяцам с прошлым периодом. Деньги — строками («1234.50»)."""
from datetime import date
from typing import Literal

from pydantic import BaseModel


class Values(BaseModel):
    revenue: str | None  # выручка, ₽; None — нет данных
    profit: str | None  # прибыль: в точках — до налога, в итогах — см. profit_kind
    margin: str | None  # маржинальность, %
    orders: int | None  # заказы (отправления без отмен); None — отправления не загружены
    ordered_qty: int | None
    ordered_amount: str | None = None  # сумма заказов, ₽ (цена в отправлении × штуки), по дню заказа
    sold_qty: int | None  # продано, шт.
    returned_qty: int | None
    returns_amount: str | None  # возвраты, ₽
    avg_price: str | None  # выручка / проданные штуки
    # чем закончились заказы (шаг 10.8a, только с outcomes=1): по дню заказа, как в кабинете Ozon
    ordered_units: int | None = None  # заказано, шт., вместе с отменёнными
    ordered_sum: str | None = None  # заказано на сумму, ₽
    cancelled_units: int | None = None
    order_returns: int | None = None  # возвращено из этих заказов, шт.
    bought_units: int | None = None  # выкуплено = заказано − отменено − возвращено (с теми, что едут)
    order_avg_price: str | None = None  # заказано на сумму / заказано, шт.


class PrevPoint(Values):
    date_from: date
    date_to: date
    partial: bool


class Point(Values):
    date_from: date
    date_to: date
    partial: bool  # неделя или месяц обрезаны краем периода
    days: int
    missing_days: int  # дней без начислений — пропуски, а не ноль
    orders_missing_days: int
    prev: PrevPoint | None = None  # та же по счёту точка прошлого периода (compare=1)


class Totals(Values):
    cancelled_after_ship: int | None = None  # из отменённых — после отправки (в пути, не забрали)
    cancelled_sum: str | None = None
    order_returns_sum: str | None = None
    in_transit: int | None = None  # из выкупленных — ещё едут
    missing_days: int
    orders_missing_days: int
    missing_cost: int  # товаров без себестоимости — их прибыль не посчитана


class Range(BaseModel):
    date_from: date
    date_to: date


class Coverage(BaseModel):
    days_total: int
    xlsx_days: int
    api_days: int
    missing_days: int
    missing: list[Range]
    orders_missing_days: int
    data_source: str  # xlsx | api | mixed | none


class Previous(BaseModel):
    date_from: date
    date_to: date
    coverage: Coverage
    totals: Totals


class Changes(BaseModel):
    revenue: str | None
    profit: str | None
    orders: str | None
    ordered_qty: str | None
    ordered_amount: str | None = None
    sold_qty: str | None
    returned_qty: str | None
    returns_amount: str | None
    avg_price: str | None
    ordered_units: str | None = None
    ordered_sum: str | None = None
    cancelled_units: str | None = None
    order_returns: str | None = None
    bought_units: str | None = None
    order_avg_price: str | None = None
    margin_pp: str | None  # маржа — в процентных пунктах


class FilterProduct(BaseModel):
    id: str
    offer_id: str
    name: str | None


class FilterCategory(BaseModel):
    id: int  # 0 — «Без категории»
    name: str
    path: str | None


class Filter(BaseModel):
    products: list[FilterProduct] | None
    category: FilterCategory | None
    product_count: int | None  # товаров в фильтре; None — магазин целиком


class Metrics(BaseModel):
    date_from: date
    date_to: date
    granularity: Literal["day", "week", "month"]
    filter: Filter
    coverage: Coverage
    profit_kind: Literal["net", "before_tax"]
    margin_before_tax: str | None = None  # при profit_kind = net — маржа до налога; иначе null (маржа и так до налога)
    totals: Totals
    points: list[Point]
    previous: Previous | None
    changes: Changes | None
    compare_note: str | None = None


class Category(BaseModel):
    id: int
    name: str
    path: str | None
    products: int


class ProductOption(BaseModel):
    id: str
    offer_id: str
    name: str | None
    category_id: int | None
    is_archived: bool


# ── «Обзор бизнеса»: лучшие и худшие товары (шаг 10.7) ──
class LeaderProduct(BaseModel):
    id: str | None  # товара нет в каталоге (продажа по артикулу из отчёта) — None
    offer_id: str
    name: str | None
    sku: str | None = None  # SKU Ozon и штрихкод — для поиска в таблице «Продажи по товарам» (правка 16.11)
    barcode: str | None = None


class ProfitLeader(BaseModel):
    product: LeaderProduct
    revenue: str
    profit: str
    margin: str | None
    qty: int


class SalesLeader(BaseModel):
    product: LeaderProduct
    qty: int  # продано сейчас, шт.
    prev_qty: int  # в прошлом периоде
    expected: str  # ожидали за дни с данными сейчас
    change_pct: str | None  # раньше не продавалось — null


class ProfitLeaders(BaseModel):
    best: list[ProfitLeader]
    worst: list[ProfitLeader]
    missing_cost: int  # товаров без себестоимости — в лидерах не участвуют
    data_source: str


class SalesLeaders(BaseModel):
    compared: bool  # хватает ли дней с данными в обоих периодах
    note: str | None
    growth: list[SalesLeader]
    decline: list[SalesLeader]
    days: int
    prev_days: int


class Leaders(BaseModel):
    date_from: str
    date_to: str
    previous: Range
    profit: ProfitLeaders
    sales: SalesLeaders


# ── «Аналитика продаж» (шаг 10.8; с 10.8a — по заказам, как в кабинете Ozon) ──
class SalesOutcome(BaseModel):
    """Чем закончились заказы — по дню заказа. Отправления за период не загружены — null (нет данных, а не 0)."""

    ordered: int | None  # заказано, шт., вместе с отменёнными
    ordered_sum: str | None  # заказано на сумму, ₽ (цена в отправлении × штуки)
    cancelled: int | None
    cancelled_after_ship: int | None  # из отменённых — после отправки (в пути, не забрали)
    cancel_share: str | None  # % от заказанного
    returned: int | None  # покупку из этих заказов вернули
    return_share: str | None
    bought: int | None  # выкуплено = заказано − отменено − возвращено (с теми, что ещё едут)
    bought_share: str | None
    in_transit: int | None  # из выкупленных — ещё едут
    avg_price: str | None  # средняя цена заказа


class SalesRow(SalesOutcome):
    product: LeaderProduct
    prev_ordered: int | None  # заказано в прошлом периоде
    expected: str | None  # ожидали с поправкой на дни с данными
    change_pct: str | None
    direction: str | None  # up | down — заметное изменение; null — в пределах колебаний или не сравнивали


class SalesTotals(SalesOutcome):
    lost_sum: str  # «потеря оборота»: отменено и возвращено по цене заказа
    postings: int  # отправлений в заказах


class SalesTable(BaseModel):
    date_from: str
    date_to: str
    previous: Range
    days: int  # дней с загруженными отправлениями
    prev_days: int
    compared: bool
    items: list[SalesRow]
    totals: SalesTotals


class SalesEventItem(BaseModel):
    product: LeaderProduct
    text: str
    link: str


class SalesEvent(BaseModel):
    day: str
    kind: str  # price | promo_in | promo_out | stockout | restock
    title: str
    count: int  # товаров в событии (в items — до 10)
    link: str
    items: list[SalesEventItem]


# ── «Аналитика прибыльности» (шаг 10.9) ──
class ProfitType(BaseModel):
    name: str  # статья начислений Ozon
    amount: str  # расход, ₽ (минус — Ozon доплатил)


class ProfitGroup(BaseModel):
    key: str  # cost | commission | logistics | ads | storage | returns | other | adjustment
    title: str
    amount: str
    share: str | None  # доля выручки, %
    prev_amount: str | None
    types: list[ProfitType]


class ProfitPrevious(BaseModel):
    date_from: str
    date_to: str
    revenue: str | None = None
    expenses: str | None = None
    profit: str | None = None
    margin: str | None = None


class ProfitStructure(BaseModel):
    date_from: str
    date_to: str
    scope: str  # store — весь магазин (как P&L), products — выбранные товары или категория
    has_data: bool
    revenue: str | None
    expenses: str | None  # = выручка − прибыль до налога
    profit: str | None  # прибыль до налога
    margin: str | None
    missing_cost: int  # товаров с продажами без себестоимости — расходы неполные
    net: str | None  # прибыль после налога и НДС — магазин целиком, налоговый профиль задан (P&L)
    groups: list[ProfitGroup]
    previous: ProfitPrevious | None


class ProfitGroupProduct(BaseModel):
    id: str | None
    offer_id: str
    name: str
    amount: str
    revenue: str
    share: str | None  # доля выручки товара, %


class ProfitGroupDetail(BaseModel):
    key: str
    title: str
    products: list[ProfitGroupProduct]
    unallocated: str | None  # начисления группы без товара — только по магазину целиком


class ProfitLineReport(BaseModel):
    id: str
    filename: str
    period: str


class ProfitLine(BaseModel):
    day: str
    type_name: str
    group: str
    amount: str  # как в начислениях: + доход, − расход
    quantity: int | None
    posting_number: str | None  # ID начисления / номер отправления Ozon
    via_posting: bool  # товар определён по номеру отправления
    by_report: bool = False  # доля хранения магазина по отчёту Ozon о размещении (4.2a)
    source: str | None  # api | xlsx
    report: ProfitLineReport | None


class ProfitLines(BaseModel):
    offer_id: str
    date_from: str
    date_to: str
    total: str  # = «начислено Ozon» товара в «Прибыли по товарам»
    count: int  # строк всего (в lines — до 500)
    lines: list[ProfitLine]


# ── ABC-анализ (шаг 10.10) ──
class AbcItem(BaseModel):
    product: LeaderProduct
    group: str | None  # A | B | C; None — значение неизвестно (прибыль без себестоимости)
    value: str | None
    rank: int | None
    share: str | None  # доля в сумме положительных, %
    cum_share: str | None  # накопленная доля с этим товаром, %
    loss: bool  # значение < 0
    prev_value: str | None
    prev_group: str | None  # группа в прошлом периоде; товара тогда не было — null
    change_pct: str | None
    revenue_group: str | None
    profit_group: str | None
    profit_loss: bool  # прибыль < 0


class AbcGroup(BaseModel):
    group: str
    count: int
    value: str
    share: str  # вклад в сумму, %
    product_share: str  # доля товаров, %


class AbcBounds(BaseModel):
    a: int
    b: int


class AbcPrevious(Range):
    has_data: bool


class AbcLoss(BaseModel):
    count: int
    value: str


class AbcCell(BaseModel):
    revenue_group: str
    profit_group: str | None  # None — нет себестоимости
    count: int


class Abc(BaseModel):
    date_from: str
    date_to: str
    criterion: str  # revenue | profit | qty
    bounds: AbcBounds
    data_source: str
    previous: AbcPrevious
    total: str  # сумма положительных значений
    groups: list[AbcGroup]
    loss: AbcLoss
    unknown: int  # товаров без значения (прибыль без себестоимости)
    items: list[AbcItem]
    matrix: list[AbcCell]


# ── «История изменений и событий» (шаг 10.11) ──
class FeedEvent(BaseModel):
    key: str
    at: str  # UTC, ISO
    kind: str  # price | promo | stock | anomaly | action | error
    kind_title: str
    title: str
    detail: str | None
    tone: str | None  # ok | bad | warn
    product: LeaderProduct | None
    link: str | None
    link_label: str | None


class FeedKind(BaseModel):
    kind: str
    title: str


class EventFeed(BaseModel):
    items: list[FeedEvent]
    next: str | None  # курсор следующей страницы (старее); null — дальше событий нет
    kinds: list[FeedKind]

"""Лесенка акций (шаг 9.2): ответы и запросы API `/promo-ladder`."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

Kind = Literal["join", "update", "leave", "raise"]


class LadderSettings(BaseModel):
    anchor_pct: Decimal  # запас якоря над целевой ценой, %
    step_pct: Decimal  # шаг между ступенями, %
    raise_target_pct: Decimal  # защитный подъём: запас над целевой, %
    raise_step_pct: Decimal  # шаг подъёма, %
    raise_every_days: int  # интервал подъёма, дней
    step_max_pct: Decimal  # шаг между ступенями — не больше, % (больше — предупреждение)
    hold_days: int  # сколько дней держится ступень, прежде чем входить в следующую


class LadderSettingsIn(BaseModel):
    anchor_pct: Decimal | None = Field(None, ge=0, le=50)
    step_pct: Decimal | None = Field(None, ge=Decimal("0.5"), le=50)
    raise_target_pct: Decimal | None = Field(None, ge=0, le=100)
    raise_step_pct: Decimal | None = Field(None, ge=Decimal("0.5"), le=20)
    raise_every_days: int | None = Field(None, ge=1, le=30)
    step_max_pct: Decimal | None = Field(None, ge=Decimal("0.5"), le=50)
    hold_days: int | None = Field(None, ge=1, le=30)


class ProductRef(BaseModel):
    id: uuid.UUID
    offer_id: str
    name: str | None = None
    ozon_sku: int | None = None


class Thresholds(BaseModel):
    breakeven: Decimal
    floor: Decimal
    floor_by: str  # margin | cost | profit
    target: Decimal | None
    anchor: Decimal | None
    raise_target: Decimal | None


class TermOut(BaseModel):
    """Условие акции (9.2a): плашка и подробнее; source: ozon | product (бустинг товара) | text (из описания)."""

    key: str
    label: str
    detail: str | None = None
    source: str


class PromoOut(BaseModel):
    """Акция товара для конструктора: кандидат или участник."""

    promotion_id: uuid.UUID
    title: str
    start: datetime | None
    end: datetime | None
    freeze: datetime | None
    max_price: Decimal | None
    participating: bool
    current_price: Decimal | None
    current_margin: Decimal | None
    whole_stock: bool
    boosting: bool
    frozen: bool
    in_plan: bool
    unknown_type: bool = False  # 9.2b: Ozon прислал тип, которого мы не знаем, — показываем без рекомендации
    highlights: list[TermOut] = []  # 2–3 главных условия (9.2a)
    terms: list[TermOut] = []  # все условия — для боковой панели


class Span(BaseModel):
    start: date
    end: date


class StepOut(BaseModel):
    promotion_id: uuid.UUID
    title: str
    start: datetime | None
    end: datetime | None
    freeze: datetime | None
    max_price: Decimal | None
    participating: bool
    current_price: Decimal | None
    whole_stock: bool
    group: int
    role: str
    position: int
    order: int | None
    goal: Decimal | None
    upper: Decimal | None
    auto_price: Decimal | None
    owner_price: Decimal | None
    price: Decimal | None
    binding: str | None
    status: str
    margin: Decimal | None
    profit: Decimal | None
    discount_pct: Decimal | None
    whole_stock_profit: Decimal | None
    warnings: list[str]
    highlights: list[TermOut] = []  # 2–3 главных условия акции (9.2a)
    # очередь по времени (правка 09.12): с какого дня ступень — цена покупателя, с какого дня отправлять вход, до какого
    # момента войти; когда её цена — цена покупателя (по ленте)
    enter_day: date | None = None
    send_from: date | None = None
    enter_to: datetime | None = None
    exit_day: date | None = None  # правка 10.12: до какого дня (включительно) ступень — цена покупателя
    days: int | None = None  # свой срок ступени владельца
    in_ozon_from: date | None = None  # правка 17.12: ступень уже в Ozon — с какого дня (её очередь — enter_day)
    visible: list[Span] = []


class TodoOut(BaseModel):
    kind: str
    promotion_id: uuid.UUID | None
    title: str
    reason: str
    price: Decimal | None
    current: Decimal | None
    old_price: Decimal | None
    deadline: datetime | None
    best_before: datetime | None
    due_at: datetime | None
    enter_day: date | None = None  # вход: с какого дня ступень — цена покупателя
    enter_from: datetime | None = None  # вход: по лесенке не раньше (раньше — можно, с предупреждением)
    exit_day: date | None = None  # выйти: последний день ступени (правка 10.12)
    visible: list[Span] = []  # когда цена этой акции — цена покупателя
    urgent: bool
    deep: bool
    step_no: int | None
    steps_total: int | None
    sendable: bool
    ready: bool
    locked: bool = False  # 9.2b: акция с общей предельной ценой — лесенка не отправляет
    hold: bool = False  # правка 17.12: поднять до цены идущей ступени — вошла в Ozon раньше очереди


class SegmentOut(BaseModel):
    start: date
    end: date
    price: Decimal
    promotions: list[uuid.UUID]
    lowest: uuid.UUID | None
    below_floor: bool
    anchor_broken: bool
    gap: bool


class PlanOut(BaseModel):
    product: ProductRef
    price: Decimal | None
    old_price: Decimal | None
    cost: Decimal | None
    on_hand: int
    now_price: Decimal | None  # цена покупателя сейчас: самая низкая из идущих акций
    thresholds: Thresholds | None
    settings: LadderSettings
    has_ladder: bool
    version_no: int | None
    saved_at: datetime | None
    recommended: bool
    stale: list[str]
    problem: str | None
    promos: list[PromoOut]
    steps: list[StepOut]
    todo: list[TodoOut]
    timeline: list[SegmentOut]
    common_count: int = 0  # акций этого товара с общей ценой или скидкой от неё — раздел «Общая цена»


class OverviewRow(BaseModel):
    product: ProductRef
    price: Decimal | None
    has_ladder: bool
    version_no: int | None
    saved_at: datetime | None
    steps: int
    promos: int
    ready: int
    urgent: int
    next: TodoOut | None
    stale: bool
    raising: bool
    can_start: bool
    target: Decimal | None
    anchor: Decimal | None
    floor: Decimal | None
    problem: str | None


class Overview(BaseModel):
    tab: str
    counts: dict[str, int]
    items: list[OverviewRow]
    settings: LadderSettings
    common_count: int = 0  # товаров в разделе «Общая цена»
    own_count: int = 0  # товаров в этом разделе


class ChoiceIn(BaseModel):
    promotion_id: uuid.UUID
    order: int | None = Field(None, ge=1, le=100)  # своё место среди усиливающих группы
    price: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)  # своя цена ступени
    days: int | None = Field(None, ge=1, le=365)  # свой срок ступени, дней (правка 10.12)


class CalculateIn(BaseModel):
    steps: list[ChoiceIn] = Field(default_factory=list, max_length=100)


class SaveIn(CalculateIn):
    note: str | None = Field(None, max_length=500)


class CloseIn(BaseModel):
    note: str | None = Field(None, max_length=500)


class ActionItemIn(BaseModel):
    product_id: uuid.UUID
    kind: Kind
    promotion_id: uuid.UUID | None = None


class DoneOut(BaseModel):
    """«Уже сделал в Ozon»: подтвердил ли Ozon, что сейчас в Ozon и что загружается, чтобы сервис это увидел."""
    done: bool
    message: str
    sync: list[str]  # какие данные поставлены на загрузку
    sync_note: str | None = None  # загрузка не началась — почему


class PreviewIn(BaseModel):
    items: list[ActionItemIn] = Field(min_length=1, max_length=500)


class ActionOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    kind: str
    promotion_id: uuid.UUID | None
    title: str
    price: Decimal | None
    old_price: Decimal | None
    current: Decimal | None
    status: str
    errors: list[str]
    warnings: list[str]
    message: str | None
    created_at: datetime
    finished_at: datetime | None


class PreviewOut(BaseModel):
    batch_id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    items: list[ActionOut]
    applicable: int
    confirmation: str | None  # confirm — галочка, word — слово «ПОДТВЕРЖДАЮ»


class ApplyIn(BaseModel):
    batch_id: uuid.UUID
    confirmed: bool = False
    confirm_word: str | None = Field(None, max_length=40)


class ApplyOut(BaseModel):
    batch_id: uuid.UUID
    items: list[ActionOut]
    counts: dict[str, int]


class VersionOut(BaseModel):
    id: uuid.UUID
    no: int
    created_at: datetime
    reason: str
    note: str | None
    closed_at: datetime | None


class HistoryOut(BaseModel):
    versions: list[VersionOut]
    actions: list[ActionOut]

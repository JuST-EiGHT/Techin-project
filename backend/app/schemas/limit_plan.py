"""Схемы плана общей цены в бустингах (шаг 9.2b)."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.prices import PricePreview
from app.schemas.promo_ladder import ProductRef, TermOut


class LevelOut(BaseModel):
    """Что будет при этой цене."""

    price: Decimal
    inside: list[str]  # названия акций, где товар
    boost: Decimal | None  # точно будет, %
    boost_to: Decimal | None  # может быть
    margin: Decimal | None
    profit: Decimal | None
    status: str  # ok | below_target | below_floor | unknown
    recommended: bool
    skipped: bool = False  # владелец не хочет держать цену ради этих акций


class OfferOut(BaseModel):
    promotion_id: uuid.UUID
    title: str
    threshold: Decimal | None
    participating: bool
    active: bool  # идёт сегодня
    start: datetime | None
    end: datetime | None
    freeze: datetime | None
    frozen: bool
    boost: Decimal | None
    boost_to: Decimal | None
    auto_added: bool  # Ozon добавил сам
    price_before_auto_add: Decimal | None
    skip: bool
    highlights: list[TermOut] = []
    terms: list[TermOut] = []


class ExtraOut(BaseModel):
    """Акция со скидкой от общей цены: решают только, входить ли."""

    promotion_id: uuid.UUID
    title: str
    participating: bool
    start: datetime | None
    end: datetime | None
    pct: Decimal | None
    price: Decimal | None
    margin: Decimal | None


class StepOut(BaseModel):
    price: Decimal
    enter: date
    exit: date | None  # пусто — держится, пока идут акции
    kind: str  # raise | lower | keep
    inside: list[str]
    joins: list[str]
    leaves: list[str]
    changes: list[str]  # акция началась или кончилась, пока цена стоит
    boost: Decimal | None
    boost_to: Decimal | None
    margin: Decimal | None
    profit: Decimal | None
    status: str
    days: int | None  # свой срок ступени
    parts: int  # за сколько изменений: за раз — не больше 20 %


class LimitTodo(BaseModel):
    kind: str  # hold | raise | lower | restore
    goal: Decimal
    price: Decimal
    reason: str


class CheckOut(BaseModel):
    status: str  # pending | ok | differs
    texts: list[str]


class LimitPlanOut(BaseModel):
    product: ProductRef
    price: Decimal | None
    old_price: Decimal | None
    cost: Decimal | None
    on_hand: int
    target: Decimal | None
    floor: Decimal | None
    floor_by: str | None
    offers: list[OfferOut]
    extras: list[ExtraOut]
    levels: list[LevelOut]
    now: LevelOut | None  # при нынешней цене
    mode: Literal["steps", "single"]
    own_price: Decimal | None
    hold_days: int
    steps: list[StepOut]
    next: StepOut | None  # первая ступень следующего цикла
    end: str | None  # levels | floor | promos
    raise_blocked: list[str]
    todo: LimitTodo | None
    has_plan: bool
    version_no: int | None
    saved_at: datetime | None
    stale: list[str]
    check: CheckOut | None
    problem: str | None
    own_count: int  # акций этого товара со своей ценой — раздел «Своя цена»


class LimitChoiceIn(BaseModel):
    mode: Literal["steps", "single"] = "steps"
    price: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)
    hold_days: int = Field(3, ge=1, le=60)
    days: dict[Decimal, int] = Field(default_factory=dict, max_length=50)
    skip: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class LimitRow(BaseModel):
    product: ProductRef
    price: Decimal | None
    offers: int
    inside: int
    now: LevelOut | None
    best: LevelOut | None
    has_plan: bool
    mode: str | None
    todo: LimitTodo | None
    next_day: date | None
    next_price: Decimal | None
    stale: bool
    problem: str | None
    can_start: bool
    due: bool


class LimitOverview(BaseModel):
    items: list[LimitRow]
    counts: dict[str, int]
    own_count: int


class LimitPreview(BaseModel):
    action_id: uuid.UUID
    goal: Decimal
    price: PricePreview


class LimitApplied(BaseModel):
    message: str


class HistoryStep(BaseModel):
    price: Decimal
    enter: date
    exit: date | None


class LimitVersionOut(BaseModel):
    no: int
    created_at: datetime
    mode: str
    closed_at: datetime | None
    steps: list[HistoryStep]


class LimitActionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    current: Decimal | None
    price: Decimal
    goal: Decimal
    status: str
    message: str | None


class LimitHistory(BaseModel):
    versions: list[LimitVersionOut]
    actions: list[LimitActionOut]

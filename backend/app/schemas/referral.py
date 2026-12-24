"""Реферальная программа (шаги 11.7–11.10): настройки, участники, отметка «отправлено», покупки друзей, награды, тексты
сообщений и напоминания."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.traffic import ProductRef

Channel = Literal["ozon_chat", "outside", "review", "other"]
Target = Literal["product", "store"]


class ProgramOut(BaseModel):
    campaign_name: str
    utm_source: str
    utm_medium: str
    store_url: str | None
    defaults: bool  # настройки ещё не меняли


class RewardRule(BaseModel):
    every: int  # промокод — за каждые N выкупленных покупок друзей
    type: Literal["percent", "currency"]
    value: Decimal
    defaults: bool
    saved_amount: Decimal | None = None  # сохранено раньше в ₽ — `value` подобран процентом


class RubPercentOut(BaseModel):
    """Скидка в ₽ → процент: Ozon принимает промокоды только в процентах."""

    amount: Decimal
    percent: Decimal
    typical_price: Decimal  # медиана цен товаров в продаже
    typical_off: Decimal
    min_off: Decimal  # у самого дешёвого товара
    max_off: Decimal  # у самого дорогого


class ReportCoverage(BaseModel):
    """С какого по какой день загружены отчёты Ozon «Внешний трафик» этого вида; нет — null."""

    orders: tuple[date, date] | None
    sources: tuple[date, date] | None


class PlaceholderOut(BaseModel):
    key: str  # в тексте — {key}
    hint: str
    required: bool
    sample: str  # для примера «как увидит человек»


class MessageTemplate(BaseModel):
    """Шаблон сообщения участнику (шаг 11.10): текущий текст, по умолчанию ли он, подстановки, пример."""

    text: str
    default: str
    is_default: bool
    placeholders: list[PlaceholderOut]
    preview: str  # текст с примером подстановок


class Messages(BaseModel):
    invite: MessageTemplate  # приглашение с личной ссылкой
    reward: MessageTemplate  # промокод в награду
    channel: str  # где обычно отправляют — для «Скопировать и отметить отправленным»


class Reminders(BaseModel):
    report_days: int  # напомнить загрузить отчёт «по заказам», если последний старше N дней
    codes_min: int  # напомнить, если свободных промокодов меньше N; 0 — не напоминать
    defaults: bool


class ReferralSettings(BaseModel):
    reward: RewardRule | None = None
    reports: ReportCoverage | None = None
    messages: Messages | None = None
    reminders: Reminders | None = None
    program: ProgramOut
    utm_prefix: str | None  # префикс магазина (11.1); нет — ссылки не собрать
    campaign: str | None  # utm_campaign программы целиком; нет префикса — null
    channels: dict[str, str]  # где отправили: ключ → название


class ProgramUpdate(BaseModel):
    campaign_name: str = Field(..., max_length=100)
    utm_source: str = Field(..., max_length=200)
    utm_medium: str = Field(..., max_length=200)
    store_url: str | None = Field(None, max_length=2000)


class ParticipantCreate(BaseModel):
    name: str = Field(..., max_length=300)  # как подписан отзыв
    product_id: uuid.UUID | None = None
    review_date: date | None = None
    note: str | None = Field(None, max_length=2000)
    target: Target = "product"  # куда ведёт ссылка: товар из отзыва или магазин


class ParticipantUpdate(BaseModel):
    """Не переданное поле не меняется; пустая заметка — убрать."""

    name: str | None = Field(None, max_length=300)
    review_date: date | None = None
    note: str | None = Field(None, max_length=2000)


class SentIn(BaseModel):
    channel: Channel
    sent_on: date | None = None  # нет — сегодня
    note: str | None = Field(None, max_length=2000)


class Sent(BaseModel):
    channel: str
    channel_title: str
    sent_on: date
    note: str | None
    marked_at: datetime


class Participant(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    product: ProductRef | None
    review_date: date | None
    note: str | None
    target: Target
    link_id: uuid.UUID
    url: str  # личная ссылка с метками
    status: Literal["new", "sent"]
    sent: Sent | None
    created_at: datetime
    deleted: bool
    stats: "FriendStats"
    rewards: "Rewards"
    message: str = ""  # приглашение по шаблону (11.10): скопировать и вставить в чат Ozon


class FriendStats(BaseModel):
    """Покупки друзей (11.8) — по отчётам Ozon «Внешний трафик»."""

    sessions: int | None  # переходы по ссылке; отчёта «по источникам трафика» нет — null
    orders: int
    bought: int  # выкуплены и не возвращены — только они дают награду
    returned: int
    waiting: int
    unverified: int
    bought_sum: Decimal
    last_order: date | None


class IssuedCode(BaseModel):
    id: uuid.UUID
    code: str
    discount: str
    valid_until: date
    issued_at: datetime
    sent_on: date | None
    sent_channel: str | None
    message: str = ""  # сообщение с промокодом по шаблону (11.10)


class Rewards(BaseModel):
    earned: int  # положено по правилу
    issued: int
    available: int  # можно выдать сейчас
    codes: list[IssuedCode]


class ParticipantCounts(BaseModel):
    all: int
    new: int
    sent: int
    bought: int  # у кого друзья выкупили хотя бы раз
    reward: int  # положена награда, ещё не выдана
    deleted: int


class ParticipantList(BaseModel):
    items: list[Participant]
    total: int
    counts: ParticipantCounts


class ParticipantEvent(BaseModel):
    kind: str
    title: str
    channel: str | None
    sent_on: date | None
    note: str | None
    created_at: datetime


class Purchase(BaseModel):
    """Заказ друга (11.8): строка отчёта «по заказам» с кодом участника и что с ним стало."""

    participant_id: uuid.UUID
    participant_name: str
    code: str
    day: date
    sku: int | None
    product_name: str
    product_id: uuid.UUID | None
    kind: Literal["session", "window"]
    qty: int
    amount: Decimal | None
    amount_no_promo: Decimal | None
    order_number: str | None  # как в отчёте Ozon — частично скрыт
    found_order: str | None  # полный номер, если нашли
    status: str
    status_title: str
    hint: str | None


class PurchaseList(BaseModel):
    items: list[Purchase]
    total: int
    counts: dict[str, int]


class RuleUpdate(BaseModel):
    """`currency` — желаемая скидка в ₽: сохраняется подобранный процент."""

    every: int = Field(..., ge=1, le=100)
    type: Literal["percent", "currency"]
    value: Decimal = Field(..., gt=0, le=1_000_000, decimal_places=2)


class ActionPreviewIn(BaseModel):
    discount_type: Literal["percent", "currency"]
    discount_value: Decimal = Field(..., gt=0, le=1_000_000, decimal_places=2)
    date_start: date | None = None
    date_end: date | None = None
    count_codes: int = Field(..., ge=1, le=1000)
    budget: int | None = Field(None, ge=1, le=100_000_000)
    title: str | None = Field(None, max_length=256)


class ActionProduct(BaseModel):
    product_id: uuid.UUID
    offer_id: str
    name: str | None
    price: Decimal | None
    discounted: Decimal | None
    unit_profit: Decimal | None
    max_percent: Decimal | None  # до скольки % скидки товар в плюсе
    reason: str | None = None


class ActionPreview(BaseModel):
    id: uuid.UUID
    title: str
    discount_type: str
    discount_value: Decimal
    date_start: date
    date_end: date
    count_codes: int
    budget: int
    products: list[ActionProduct]
    blocked: list[ActionProduct]
    ozon_request: dict  # что уйдёт в Ozon — как есть
    expires_at: datetime


class ApplyIn(BaseModel):
    confirmed: bool = False


class ActionRow(BaseModel):
    id: uuid.UUID
    status: str
    status_title: str
    ozon_action_id: int | None
    title: str
    discount_type: str
    discount_value: Decimal
    date_start: date
    date_end: date
    active: bool
    count_codes: int
    budget: int
    products: int
    blocked: int
    error: str | None
    created_at: datetime
    codes_loaded_at: datetime | None
    codes: int
    issued: int
    free: int


class MessagesUpdate(BaseModel):
    """Пустой текст или как по умолчанию — действует текст по умолчанию."""

    invite: str | None = Field(None, max_length=4000)
    reward: str | None = Field(None, max_length=4000)
    channel: Channel = "ozon_chat"


class RemindersUpdate(BaseModel):
    report_days: int
    codes_min: int


class RewardSentIn(BaseModel):
    channel: Channel
    sent_on: date | None = None
    note: str | None = Field(None, max_length=2000)


Participant.model_rebuild()

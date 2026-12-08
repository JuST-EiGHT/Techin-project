import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ReferralProgram(Base):
    """Настройки реферальной программы магазина (шаг 11.7): метки личных ссылок и ссылка на магазин. Нет строки — значения
    по умолчанию (engine/referral). Меняются на месте (как настройки), новые значения — только для новых участников:
    отправленные ссылки не переписываются."""

    __tablename__ = "referral_programs"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    campaign_name: Mapped[str] = mapped_column(String(64), nullable=False)  # utm_campaign после префикса
    utm_source: Mapped[str] = mapped_column(String(200), nullable=False)
    utm_medium: Mapped[str] = mapped_column(String(200), nullable=False)
    store_url: Mapped[str | None] = mapped_column(Text)  # страница магазина в Ozon — для ссылок «на магазин»
    # правило награды (шаг 11.9): за каждые N выкупленных покупок друзей — промокод; скидка % или ₽; нет — по умолчанию
    reward_every: Mapped[int | None] = mapped_column(Integer)
    reward_type: Mapped[str | None] = mapped_column(String(8))  # percent | currency
    reward_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # тексты сообщений участнику (шаг 11.10): нет — текст по умолчанию (engine/referral_messages)
    invite_text: Mapped[str | None] = mapped_column(Text)
    reward_text: Mapped[str | None] = mapped_column(Text)
    default_channel: Mapped[str | None] = mapped_column(String(16))  # где обычно отправляют — для «Скопировать и отметить»
    # напоминания: отчёт «по заказам» старше N дней; свободных промокодов меньше N; нет — по умолчанию
    report_days: Mapped[int | None] = mapped_column(Integer)
    codes_min: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ReferralParticipant(Base):
    """Участник реферальной программы: тот, кто оставил отзыв (добавляет продавец). Личная ссылка — запись истории ссылок
    (`traffic_links.link_id`) с кодом участника в utm_content. Имя, дата отзыва и заметка правятся на месте (справочник);
    удаление — `deleted_at`, ссылка остаётся (её уже могли отправить). Что происходило — `referral_events`."""

    __tablename__ = "referral_participants"
    __table_args__ = (
        Index("ix_referral_participants_code", "user_id", "code", unique=True),
        Index("ix_referral_participants_user", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)  # в ссылке: utm_content=ref_<код>
    name: Mapped[str] = mapped_column(String(200), nullable=False)  # как подписан отзыв
    product_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("products.id", ondelete="SET NULL"))
    review_date: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    target: Mapped[str] = mapped_column(String(16), nullable=False)  # product | store — куда ведёт ссылка
    link_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)  # traffic_links.link_id
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReferralEvent(Base):
    """Что происходило с участником: добавлен, ссылка отправлена (канал, заметка), отметка снята, убран, возвращён.
    Только добавление (правило 12); статус «отправлена» — по последнему событию sent / unsent."""

    __tablename__ = "referral_events"
    __table_args__ = (Index("ix_referral_events_participant", "user_id", "participant_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    participant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("referral_participants.id", ondelete="CASCADE"), nullable=False)
    # created | sent | unsent | deleted | restored | reward_issued | reward_sent
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    channel: Mapped[str | None] = mapped_column(String(16))  # у sent: ozon_chat | outside | review | other
    sent_on: Mapped[date | None] = mapped_column(Date)  # у sent: когда отправили (по словам продавца)
    reward_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # у reward_issued / reward_sent — какая награда (11.9)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReferralAction(Base):
    """Акция «Скидка по промокоду» для наград программы (шаг 11.9). Предпросмотр — запись `preview` (живёт 15 минут, одна
    попытка); попытка создать в Ozon — новая запись со ссылкой на предпросмотр (`preview_id`, уникальна) и итогом:
    applied / failed / unknown. Что отправили и что ответил Ozon — здесь и в журнале действий (правило 6)."""

    __tablename__ = "referral_actions"
    __table_args__ = (
        Index("ix_referral_actions_user", "user_id", "created_at"),
        Index("ix_referral_actions_preview", "preview_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)  # preview | applied | failed | unknown
    preview_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # у попытки — её предпросмотр
    ozon_action_id: Mapped[int | None] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    discount_type: Mapped[str] = mapped_column(String(8), nullable=False)  # percent | currency
    discount_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    date_start: Mapped[date] = mapped_column(Date, nullable=False)
    date_end: Mapped[date] = mapped_column(Date, nullable=False)
    count_codes: Mapped[int] = mapped_column(Integer, nullable=False)
    budget: Mapped[int] = mapped_column(Integer, nullable=False)
    products: Mapped[list] = mapped_column(JSON, nullable=False)  # прошли проверку: цена, со скидкой, прибыль
    blocked: Mapped[list | None] = mapped_column(JSON)  # не прошли — с причиной
    ozon_requests: Mapped[list | None] = mapped_column(JSON)  # что отправили в Ozon и что он ответил
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    codes_loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReferralCode(Base):
    """Промокод акции — из файла Ozon (`/v1/seller-actions/voucher/get`). Только добавление; кому выдан — `referral_rewards`."""

    __tablename__ = "referral_codes"
    __table_args__ = (Index("ix_referral_codes_action_code", "action_id", "code", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    action_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("referral_actions.id", ondelete="CASCADE"),
                                                 nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReferralReward(Base):
    """Награда участнику: выданный промокод (код — одному участнику, повторно не выдаётся). Только добавление; отправили
    человеку — событие `reward_sent`."""

    __tablename__ = "referral_rewards"
    __table_args__ = (
        Index("ix_referral_rewards_code", "code_id", unique=True),
        Index("ix_referral_rewards_participant", "user_id", "participant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    participant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("referral_participants.id", ondelete="CASCADE"), nullable=False)
    code_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("referral_codes.id", ondelete="CASCADE"), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

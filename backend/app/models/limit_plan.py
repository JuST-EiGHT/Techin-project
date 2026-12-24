"""План общей цены товара (шаг 9.2b, docs/prompts/9.2b_limit_price.md): в «Эластичном» и «Максимальных бустингах» у
товара одна предельная цена — план говорит, какой ей быть и по какой день.

Правило 12: ничего не удаляется. План закрывают датой, правка — новая версия со своими ступенями и основанием (порогами,
на которых построен), отправка — запись `limit_plan_actions`: предпросмотр и итог, применяется один раз. Подробности
запроса и ответа Ozon — в `price_changes` и `audit_log` (6.2). Сами дни ступеней идут от того, с какого дня стоит цена в
Ozon, поэтому считаются заново каждый день; строки ступеней — как план выглядел при сохранении.
"""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

STEPS, SINGLE = "steps", "single"  # ступени по порогам | одна цена


class LimitPlan(Base):
    """План товара. Открытый у товара один; закрытие — дата, строка остаётся."""

    __tablename__ = "limit_plans"
    __table_args__ = (
        Index(
            "uq_limit_plans_open", "product_id", unique=True,
            postgresql_where=text("closed_at IS NULL"), sqlite_where=text("closed_at IS NULL"),
        ),
        Index("ix_limit_plans_user", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LimitPlanVersion(Base):
    """Версия: выбор владельца и данные, на которых он сделан."""

    __tablename__ = "limit_plan_versions"
    __table_args__ = (UniqueConstraint("plan_id", "no", name="uq_limit_plan_versions_no"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("limit_plans.id", ondelete="CASCADE"), index=True, nullable=False
    )
    no: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mode: Mapped[str] = mapped_column(String(8), nullable=False)  # steps | single
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # одна цена: своя; пусто — рекомендуемая
    hold_days: Mapped[int] = mapped_column(Integer, nullable=False)  # срок ступени, дней
    days: Mapped[dict] = mapped_column(JSON, nullable=False)  # свой срок: цена ступени → дней
    skip: Mapped[list] = mapped_column(JSON, nullable=False)  # акции, ради порога которых цену не снижаем
    # с какого момента идёт цикл ступеней; True — цена уже стояла на первой ступени, её дни считаем с этого момента
    cycle_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cycle_kept: Mapped[bool] = mapped_column(Boolean, nullable=False)
    basis: Mapped[dict] = mapped_column(JSON, nullable=False)  # пороги и даты акций, нижняя граница, цена


class LimitPlanStep(Base):
    """Ступень — как была при сохранении версии."""

    __tablename__ = "limit_plan_steps"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("limit_plan_versions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    no: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    enter_day: Mapped[date] = mapped_column(Date, nullable=False)
    exit_day: Mapped[date | None] = mapped_column(Date)  # пусто — пока идут акции
    margin: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    profit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    boost: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    promotions: Mapped[list] = mapped_column(JSON, nullable=False)  # акции, где товар при этой цене


class LimitPlanAction(Base):
    """Отправка цены плана: предпросмотр и итог."""

    __tablename__ = "limit_plan_actions"
    __table_args__ = (Index("ix_limit_plan_actions_product", "product_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("limit_plan_versions.id", ondelete="CASCADE"), nullable=False
    )
    current: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # было
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # отправляем
    goal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # к чему идём (за раз — не больше 20 %)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # как у отправок лесенки
    errors: Mapped[list | None] = mapped_column(JSON)
    warnings: Mapped[list | None] = mapped_column(JSON)
    fresh: Mapped[dict | None] = mapped_column(JSON)  # акции из Ozon при предпросмотре — перед отправкой сверяются
    expected: Mapped[dict | None] = mapped_column(JSON)  # акция → будет ли в ней товар; после загрузки сверяем
    price_change_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("price_changes.id"))
    message: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

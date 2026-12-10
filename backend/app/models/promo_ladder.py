"""Лесенка акций (шаг 9.2, docs/PROMO_LADDER.md): лесенка товара, её версии со ступенями и отправки в Ozon.

Правило 12: ничего не удаляется.
- Лесенку закрывают датой `closed_at`. Открытая у товара одна — частичный уникальный индекс.
- Правка плана — новая версия со своими ступенями и основанием (данными, на которых построен план).
- Отправка — запись `promo_ladder_actions`: предпросмотр и итог. Предпросмотр живёт 15 минут, применяется один раз —
  статус меняется с preview условным UPDATE, как попытка в 6.2. Подробности запроса и ответа Ozon — в `audit_log` и
  `price_changes` того действия, которое выполнило отправку (4.3 или 6.2).
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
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

# версия: создана, изменена владельцем, пересчитана после изменения данных
CREATED, EDITED, RECALCULATED = "created", "edited", "recalculated"
# отправка
PREVIEW, BLOCKED, STALE, SENDING = "preview", "blocked", "stale", "sending"
APPLIED, REJECTED, FAILED, UNKNOWN, SKIPPED = "applied", "rejected", "failed", "unknown", "skipped"
# сделано владельцем в кабинете Ozon, сервис сверил с Ozon (отметка «Уже сделал в Ozon», правка 10.12.2026)
OUTSIDE = "outside"
FINAL = (APPLIED, REJECTED, FAILED, UNKNOWN, SKIPPED, STALE, OUTSIDE)


class PromoLadder(Base):
    """Лесенка товара. Закрытие — дата, строка остаётся."""

    __tablename__ = "promo_ladders"
    __table_args__ = (
        Index(
            "uq_promo_ladders_open", "product_id", unique=True,
            postgresql_where=text("closed_at IS NULL"), sqlite_where=text("closed_at IS NULL"),
        ),
        Index("ix_promo_ladders_user", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_note: Mapped[str | None] = mapped_column(Text)


class PromoLadderVersion(Base):
    """Версия плана: настройки, основание, почему создана. Правка — новая версия."""

    __tablename__ = "promo_ladder_versions"
    __table_args__ = (UniqueConstraint("ladder_id", "no", name="uq_promo_ladder_versions_no"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ladder_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("promo_ladders.id", ondelete="CASCADE"), index=True, nullable=False
    )
    no: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 2, …
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str] = mapped_column(String(16), nullable=False)  # created | edited | recalculated
    settings: Mapped[dict] = mapped_column(JSON, nullable=False)  # запас якоря, шаг, маржи, защитный подъём
    basis: Mapped[dict] = mapped_column(JSON, nullable=False)  # данные, на которых построен план
    note: Mapped[str | None] = mapped_column(Text)


class PromoLadderStep(Base):
    """Ступень версии: акция, место, цена по расчёту и своя цена владельца — как было при сохранении."""

    __tablename__ = "promo_ladder_steps"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("promo_ladder_versions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    promotion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("promotions.id", ondelete="CASCADE"), nullable=False
    )
    group_no: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)  # место в группе: 1 — якорь
    role: Mapped[str] = mapped_column(String(8), nullable=False)  # anchor | booster
    owner_order: Mapped[int | None] = mapped_column(Integer)  # своё место среди усиливающих
    owner_days: Mapped[int | None] = mapped_column(Integer)  # свой срок ступени, дней (правка 10.12)
    auto_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    owner_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    binding: Mapped[str | None] = mapped_column(String(16))  # какой порог задал цену
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    margin: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    profit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    max_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # цена входа Ozon при сохранении


class PromoLadderAction(Base):
    """Отправка в Ozon по лесенке: предпросмотр и итог (вход, цена в акции, выход, подъём цены без скидок)."""

    __tablename__ = "promo_ladder_actions"
    __table_args__ = (
        Index("ix_promo_ladder_actions_batch", "batch_id"),
        Index("ix_promo_ladder_actions_product", "product_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)  # preview_id
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    ladder_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("promo_ladders.id", ondelete="SET NULL"))
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("promo_ladder_versions.id", ondelete="SET NULL")
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    batch_no: Mapped[int] = mapped_column(Integer, nullable=False)  # порядок в списке
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # join | update | leave | raise
    promotion_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("promotions.id", ondelete="SET NULL"))
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # новая цена: в акции или без скидок
    old_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # подъём: новая зачёркнутая
    current: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # было
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    errors: Mapped[list | None] = mapped_column(JSON)
    warnings: Mapped[list | None] = mapped_column(JSON)
    fresh: Mapped[dict | None] = mapped_column(JSON)  # данные Ozon в предпросмотре — перед отправкой сверяются
    price_change_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("price_changes.id"))  # 6.2
    message: Mapped[str | None] = mapped_column(Text)  # итог понятным текстом
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

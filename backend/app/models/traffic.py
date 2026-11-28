import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TrafficLink(Base):
    """Ссылка «Внешнего трафика» с UTM-метками (шаг 11.2). Версии одной ссылки (`link_id`, `version`): правка — новая
    строка, прежняя получает `superseded_at`; удаление — `deleted_at` у действующей строки, «Вернуть» — новая версия.
    Записи не удаляются и не перезаписываются (правило 12). Действующая версия — без `superseded_at`."""

    __tablename__ = "traffic_links"
    __table_args__ = (
        Index("ix_traffic_links_user_current", "user_id", "superseded_at"),
        Index("ix_traffic_links_link", "link_id", "version", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    link_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)  # одно «Собрать ссылки» — один batch
    product_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("products.id", ondelete="SET NULL"))
    source_url: Mapped[str] = mapped_column(Text, nullable=False)  # что размечено — без меток, свои параметры сохранены
    section: Mapped[str] = mapped_column(String(16), nullable=False)  # product | seller | brand | highlight
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    campaign: Mapped[str] = mapped_column(String(100), nullable=False)  # utm_campaign целиком, с префиксом
    campaign_name: Mapped[str] = mapped_column(String(64), nullable=False)  # после префикса — для фильтров и правки
    utm_source: Mapped[str] = mapped_column(String(200), nullable=False)
    utm_medium: Mapped[str] = mapped_column(String(200), nullable=False)
    utm_term: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    utm_content: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    url: Mapped[str] = mapped_column(Text, nullable=False)  # ссылка с метками
    # из кабинета Ozon (сервис их не создаёт): диплинк — https://ozon.onelink.me/…, перестаёт работать через 30 дней без
    # переходов; с какого момента он у ссылки — для отсчёта, пока нет переходов из отчётов (11.3). Подменный артикул — O-…
    deeplink: Mapped[str | None] = mapped_column(Text)
    deeplink_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    substitute_code: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TrafficLinkOpen(Base):
    """«Открыть ссылку» в сервисе по ссылке с диплинком: переход продлевает её ещё на 30 дней. Только добавление."""

    __tablename__ = "traffic_link_opens"
    __table_args__ = (Index("ix_traffic_link_opens_link", "user_id", "link_id", "opened_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    link_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TrafficReport(Base):
    """Загруженный отчёт Ozon «Внешний трафик» (шаг 11.3, в составе 11.8): файл как есть (правило 12) и что из него
    прочитано. Тот же файл второй раз не сохраняется; более новый отчёт за те же дни заменяет старый в расчётах (строки
    старого остаются). Скрыть — `deleted_at`, файл остаётся."""

    __tablename__ = "traffic_reports"
    __table_args__ = (
        Index("ix_traffic_reports_user", "user_id", "kind", "uploaded_at"),
        Index("ix_traffic_reports_sha", "user_id", "file_sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # sources | orders
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    period_from_name: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    has_detail: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # номера заказов есть
    rows_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warnings: Mapped[list | None] = mapped_column(JSON)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TrafficOrderRow(Base):
    """Заказ из отчёта «по заказам» (лист «Детализация по заказам»; без него — итог по товару за день). Производная:
    пересоздаётся из файла."""

    __tablename__ = "traffic_order_rows"
    __table_args__ = (
        Index("ix_traffic_order_rows_report", "report_id"),
        Index("ix_traffic_order_rows_user_content", "user_id", "content"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("traffic_reports.id", ondelete="CASCADE"),
                                                 nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    sku: Mapped[int | None] = mapped_column(BigInteger)
    product_name: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    utm_source: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    utm_medium: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    campaign: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    content: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    term: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # session | window
    qty: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))  # «по предельной цене»
    amount_no_promo: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))  # «по предельной цене без акций»
    order_number: Mapped[str | None] = mapped_column(String(64))  # как в отчёте, частично скрыт


class TrafficSourceRow(Base):
    """Строка отчёта «по источникам трафика»: день и метки — сессии, карточка, корзина, заказы. Производная."""

    __tablename__ = "traffic_source_rows"
    __table_args__ = (
        Index("ix_traffic_source_rows_report", "report_id"),
        Index("ix_traffic_source_rows_user_content", "user_id", "content"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("traffic_reports.id", ondelete="CASCADE"),
                                                 nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    utm_source: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    utm_medium: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    campaign: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    content: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    term: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    page_type: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    sessions: Mapped[int | None] = mapped_column(Integer)
    card_views: Mapped[int | None] = mapped_column(Integer)
    cart: Mapped[int | None] = mapped_column(Integer)
    favorites: Mapped[int | None] = mapped_column(Integer)
    bounces: Mapped[int | None] = mapped_column(Integer)
    duration_s: Mapped[int | None] = mapped_column(Integer)
    session_qty: Mapped[int | None] = mapped_column(Integer)
    session_sum: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    session_sum_no_promo: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    window_qty: Mapped[int | None] = mapped_column(Integer)
    window_sum: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    window_sum_no_promo: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))

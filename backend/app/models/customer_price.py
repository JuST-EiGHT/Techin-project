import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.audit import JSONData


class CustomerPrice(Base):
    """Цена для покупателя (шаг 4.3b): «Цена на сайте» из кабинета Ozon — со скидкой за счёт Ozon и акциями.

    Снимки из `/v1/product/prices/details`: новая строка — только когда цена для покупателя или предельная цена
    изменились; старые не меняются и не удаляются (правило 12). Нет поля в ответе — None (нет данных), не 0. Своя цена
    продавца — в `product_prices`; расчёты (маржа, прибыль, минимальная цена) идут от неё, эта цена — только для показа.
    """

    __tablename__ = "customer_prices"
    __table_args__ = (Index("ix_customer_prices_product_snapshot", "product_id", "snapshot_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    customer_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # customer_price.amount
    currency: Mapped[str | None] = mapped_column(String(8))  # customer_price.currency
    price_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # price.amount — предельная цена без акций
    raw: Mapped[dict | None] = mapped_column(JSONData)  # исходные customer_price, price, discount_percent из ответа Ozon

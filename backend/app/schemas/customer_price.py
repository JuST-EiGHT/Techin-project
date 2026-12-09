from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel


class CustomerPriceFields(BaseModel):
    """Цена для покупателя и СПП (шаг 4.3b) — в строках таблиц с ценой товара. Нет данных — None, не 0."""

    customer_price: Decimal | None = None  # «Цена на сайте» из кабинета Ozon: со скидкой Ozon и акциями
    customer_price_at: datetime | None = None  # когда Ozon прислал эту цену (снимок)
    spp_pct: int | None = None  # скидка Ozon от вашей цены, целые %
    spp_higher: bool = False  # цена для покупателя выше вашей — СПП не показываем, объясняем

"""Цена для покупателя и СПП в строках таблиц (шаг 4.3b): одни и те же поля во всех списках с ценой товара.

Только для показа: прибыль, маржа, минимальная цена считаются от вашей цены (скидку за свой счёт оплачивает Ozon).
"""
import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.customer_price import Point, history, spp
from app.engine.products import positive
from app.models.customer_price import CustomerPrice
from app.models.product import ProductPrice
from app.schemas.sync import utc
from app.services.sync.customer_prices import latest
from app.services.sync.finance import MSK
from app.services.sync.products import latest_prices

__all__ = ["EMPTY", "block", "by_product", "fields", "latest"]

EMPTY = {"customer_price": None, "customer_price_at": None, "spp_pct": None, "spp_higher": False}


def fields(price: Decimal | None, cp: CustomerPrice | None) -> dict:
    """Поля строки: цена для покупателя, когда загружена, СПП от вашей цены `price`. Нет снимка — нет данных."""
    if cp is None:
        return dict(EMPTY)
    s = spp(price, cp.customer_price)
    at: datetime | None = utc(cp.snapshot_at)
    return {"customer_price": cp.customer_price, "customer_price_at": at, "spp_pct": s.pct, "spp_higher": s.higher}


async def by_product(db: AsyncSession, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """Поля строки для списков, где нет контекста расчёта цен (акции): ваша цена — последний снимок цен."""
    ids = list(set(product_ids))
    own, customer = await latest_prices(db, ids), await latest(db, ids)
    return {pid: fields(positive(own[pid].price) if pid in own else None, customer.get(pid)) for pid in ids}


async def _points(db: AsyncSession, model, field: str, product_id: uuid.UUID, start: datetime) -> list[Point]:
    """Снимки внутри периода и последний до него (цена держится до следующего снимка) — точки по дням по Москве."""
    inside = (await db.execute(
        select(model).where(model.product_id == product_id, model.snapshot_at >= start).order_by(model.snapshot_at)
    )).scalars().all()
    before = (await db.execute(
        select(model).where(model.product_id == product_id, model.snapshot_at < start)
        .order_by(model.snapshot_at.desc()).limit(1)
    )).scalar_one_or_none()
    return [Point(utc(s.snapshot_at).astimezone(MSK).date(), getattr(s, field))
            for s in ([before] if before else []) + list(inside)]


async def block(db: AsyncSession, product_id: uuid.UUID, own_price: Decimal | None, current: CustomerPrice | None,
                date_from: date, date_to: date) -> dict:
    """«Цена для покупателя» на странице товара: сейчас (цена, СПП, когда обновлено) и по дням рядом с вашей ценой."""
    start = datetime.combine(date_from, time(), MSK).astimezone(UTC)
    customer = await _points(db, CustomerPrice, "customer_price", product_id, start)
    own = await _points(db, ProductPrice, "price", product_id, start)
    days = history(own, customer, date_from, date_to)
    return {
        "now": fields(own_price, current),
        "known": current is not None,
        "days": days,
    }

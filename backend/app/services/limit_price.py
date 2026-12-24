"""Что станет с участием товаров в акциях с общей предельной ценой при изменении цены (шаг 9.2b, этап 1).

Данные — последняя загрузка акций магазина; в Ozon не ходим и ничего не меняем."""
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import limit_price as engine
from app.engine.products import positive
from app.models.promotion import Promotion, PromotionProduct
from app.schemas.sync import utc


async def load_offers(
    db: AsyncSession, user_id: uuid.UUID, product_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, list[engine.Offer]]:
    """Незакончившиеся акции с общей ценой по товарам."""
    now = datetime.now(UTC)
    rows = (await db.execute(
        select(PromotionProduct, Promotion).join(Promotion, Promotion.id == PromotionProduct.promotion_id).where(
            Promotion.user_id == user_id, PromotionProduct.product_id.in_(list(product_ids)),
            PromotionProduct.left_at.is_(None),
        ).order_by(Promotion.date_to, Promotion.title))).all()
    out: dict[uuid.UUID, list[engine.Offer]] = {}
    for row, promo in rows:
        end = utc(promo.date_to)
        if not engine.is_common_price(promo.title, promo.action_type) or (end is not None and end <= now):
            continue
        out.setdefault(row.product_id, []).append(engine.Offer(
            key=str(promo.id), title=promo.title, threshold=positive(row.max_action_price),
            participating=row.is_active, start=utc(promo.date_from), end=end, freeze=utc(promo.freeze_date)))
    return out


def warnings(offers: list[engine.Offer] | None, before: Decimal | None, after: Decimal | None) -> list[str]:
    """Предупреждения для предпросмотра новой цены товара."""
    if not offers or after is None or after <= 0:
        return []
    now = datetime.now(UTC)
    return engine.texts(engine.effect(offers, before, after, now), now)

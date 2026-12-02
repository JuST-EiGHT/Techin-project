"""Условия акции (шаг 9.2a) по данным сервиса: акция и товар в ней → `engine/promo_terms`."""
from datetime import datetime

from app.engine import promo_terms as pt
from app.engine.products import positive
from app.models.promotion import Promotion, PromotionProduct
from app.schemas.sync import utc


def info(p: Promotion) -> pt.PromoInfo:
    return pt.PromoInfo(
        title=p.title, description=p.description, start=utc(p.date_from), end=utc(p.date_to), freeze=utc(p.freeze_date),
        whole_stock=p.whole_stock, discount_type=p.discount_type, discount_value=p.discount_value,
        is_voucher_action=bool(p.is_voucher_action), with_targeting=bool(p.with_targeting),
        order_amount=p.order_amount, banned_products_count=p.banned_products_count,
    )


def boost(r: PromotionProduct | None) -> pt.Boost | None:
    if r is None:
        return None
    b = pt.Boost(positive(r.current_boost), positive(r.min_boost), positive(r.max_boost),
                 positive(r.price_min_elastic), positive(r.price_max_elastic))
    return b if b.known else None


def of(p: Promotion, now: datetime, r: PromotionProduct | None = None) -> tuple[list[pt.Term], list[pt.Term]]:
    """(все условия, 2–3 главных) — у товара с бустингом от Ozon — с его бустингом."""
    items = pt.terms(info(p), now, boost(r))
    return items, pt.highlights(items, now, utc(p.freeze_date))

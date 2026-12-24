"""«Аналитика продаж» (шаг 10.8; с 10.8a — по заказам, как в кабинете Ozon): заказы по товарам за период, события,
которые влияли на продажи, выгрузка в Excel.

Показатели и графики — общие `/analytics/metrics` (10.3, `outcomes=1`); здесь — то, чего там нет:
- таблица по товарам (10.8a, решение владельца 18.12.2026): по дню заказа — заказано (с отменами), отменено, возвращено,
  выкуплено и их доли, заказано на сумму, средняя цена заказа (`engine/order_outcomes`, данные — `services/order_outcomes`);
  заказано к прошлому сопоставимому периоду с поправкой на дни с данными и значимостью, как в «Обзоре»
  (`engine/leaders.compare_qty`); дни без загруженных отправлений — нет данных, а не 0;
- события по дням (`engine/sales_events`): цена, вход и выход из акции, «нет остатка» и «снова в наличии».
Фильтр товаров и категории — как у показателей (`analytics._products`). Ответы кэшируются вместе с P&L (5 минут).
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import leaders as lead
from app.engine import order_outcomes as oo
from app.engine import sales_events as ev
from app.models.price_change import APPLIED, UNKNOWN, PriceChange
from app.models.product import Product, ProductPrice
from app.models.promotion import Promotion, PromotionProduct
from app.models.warehouse import ProductStock, Warehouse
from app.schemas.sync import utc
from app.services import order_outcomes, pnl_service
from app.services.analytics import MSK, AnalyticsError, _out, _products
from app.services.dashboard import previous_period
from app.services.pnl_cache import cache
from app.services.xlsx_export import Col, table_xlsx

def _check(date_from: date, date_to: date) -> None:
    try:
        pnl_service.PnLRequest(date_from, date_to).check()
    except pnl_service.PnLRequestError as exc:
        raise AnalyticsError(str(exc)) from None


def _bounds(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """Период по Москве — в моменты UTC: [начало первого дня, начало дня после последнего)."""
    start = datetime.combine(date_from, time(), MSK).astimezone(timezone.utc)
    end = datetime.combine(date_to + timedelta(days=1), time(), MSK).astimezone(timezone.utc)
    return start, end


def _day(dt: datetime) -> date:
    return utc(dt).astimezone(MSK).date()


# ── таблица по товарам ──
NO_OFFER = "—"  # позиции отправлений без артикула — одной строкой, чтобы итог таблицы совпал с цифрами страницы


def _share(part: int, whole: int) -> Decimal | None:
    return None if whole <= 0 else (Decimal(part) / whole * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)


def _row(o: oo.Outcome | None, known: bool) -> dict:
    """Цифры строки по исходу заказов; отправления за период не загружены — None (нет данных, а не 0)."""
    if not known:
        return {k: None for k in ("ordered", "ordered_sum", "cancelled", "cancelled_after_ship", "cancel_share",
                                  "returned", "return_share", "bought", "bought_share", "in_transit", "avg_price")}
    o = o or oo.Outcome()
    return {
        "ordered": o.ordered, "ordered_sum": o.ordered_sum, "cancelled": o.cancelled,
        "cancelled_after_ship": o.cancelled_after_ship, "cancel_share": _share(o.cancelled, o.ordered),
        "returned": o.returned, "return_share": _share(o.returned, o.ordered),
        "bought": o.bought, "bought_share": _share(o.bought, o.ordered), "in_transit": o.in_transit,
        "avg_price": (o.ordered_sum / o.ordered).quantize(Decimal("0.01"), ROUND_HALF_UP) if o.ordered else None,
    }


async def table(db: AsyncSession, store_id: uuid.UUID, date_from: date, date_to: date,
                product_ids: list[uuid.UUID] | None = None, category_id: int | None = None) -> dict:
    """Заказы по товарам за период (шаг 10.8a, как в кабинете Ozon — по дню заказа): заказано (с отменами), отменено,
    возвращено, выкуплено, их доли, заказано на сумму, средняя цена заказа, заказано к прошлому периоду."""
    _check(date_from, date_to)
    product_ids = sorted(set(product_ids or []), key=str)
    params = {"from": date_from.isoformat(), "to": date_to.isoformat(), "products": [str(p) for p in product_ids],
              "category": category_id}
    if (hit := await cache.get(store_id, "sales-table", params)) is not None:
        return hit
    products = await _products(db, store_id, product_ids, category_id)
    offers = None if products is None else {p.offer_id for p in products}
    catalog = {p.offer_id: p for p in (await db.execute(select(Product).where(Product.user_id == store_id))).scalars()}

    prev_from, prev_to = previous_period(date_from, date_to)
    rows, days = await order_outcomes.load(db, store_id, date_from, date_to, offers)
    prev_rows, prev_days = await order_outcomes.load(db, store_id, prev_from, prev_to, offers)
    now, prev = oo.by_offer(rows), oo.by_offer(prev_rows)

    keys = {o for o, v in now.items() if v.ordered} | {o for o, v in prev.items() if v.ordered}
    if offers is not None:
        keys |= offers  # выбранные товары — строкой даже без заказов
    items = []
    for offer in keys:
        ordered = now[offer].ordered if offer in now else 0
        prev_ordered = prev[offer].ordered if offer in prev else 0
        c = lead.compare_qty(ordered, prev_ordered, len(days), len(prev_days))
        p = catalog.get(offer) if offer else None
        items.append({
            "product": {"id": str(p.id) if p else None, "offer_id": offer or NO_OFFER, "name": p.name if p else None,
                        "sku": str(p.ozon_sku) if p and p.ozon_sku else None, "barcode": p.barcode if p else None},
            **_row(now.get(offer), bool(days)),
            "prev_ordered": prev_ordered if prev_days else None,
            "expected": c.expected if c else None, "change_pct": c.change_pct if c else None,
            "direction": c.direction if c else None,
        })
    items.sort(key=lambda i: (-(i["ordered"] or 0), i["product"]["offer_id"]))
    total = oo.Outcome()
    for offer in keys:
        if offer in now:
            total.add(now[offer])
    out = _out({
        "date_from": date_from, "date_to": date_to, "previous": {"date_from": prev_from, "date_to": prev_to},
        "days": len(days), "prev_days": len(prev_days),
        "compared": len(days) >= lead.MIN_DAYS and len(prev_days) >= lead.MIN_DAYS,
        "items": items, "totals": {**_row(total, True), "lost_sum": total.lost_sum, "postings": len(total.postings)},
    })
    await cache.set(store_id, "sales-table", params, out)
    return out


# ── события ──
async def _price_raw(db: AsyncSession, store_id: uuid.UUID, start: datetime, end: datetime,
                     refs: dict[uuid.UUID, ev.ProductRef]) -> list[ev.Raw]:
    ids = list(refs)
    before = (select(ProductPrice.product_id, func.max(ProductPrice.snapshot_at).label("mx"))
              .where(ProductPrice.product_id.in_(ids), ProductPrice.snapshot_at < start)
              .group_by(ProductPrice.product_id).subquery())
    start_price = {s.product_id: s.price for s in (await db.execute(select(ProductPrice).join(
        before, and_(ProductPrice.product_id == before.c.product_id, ProductPrice.snapshot_at == before.c.mx)))).scalars()}
    series: dict[uuid.UUID, list] = {}
    for s in (await db.execute(select(ProductPrice).where(
        ProductPrice.product_id.in_(ids), ProductPrice.snapshot_at >= start, ProductPrice.snapshot_at < end,
    ).order_by(ProductPrice.snapshot_at))).scalars():
        series.setdefault(s.product_id, []).append((_day(s.snapshot_at), s.price))
    service: set[tuple[uuid.UUID, date, Decimal]] = {
        (pid, _day(at), Decimal(price)) for pid, at, price in await db.execute(
            select(PriceChange.product_id, PriceChange.created_at, PriceChange.price_after).where(
                PriceChange.user_id == store_id, PriceChange.product_id.in_(ids),
                PriceChange.status.in_((APPLIED, UNKNOWN)), PriceChange.price_after.is_not(None),
                PriceChange.created_at >= start - timedelta(days=1), PriceChange.created_at < end))
    }
    return [ev.price_raw(day, refs[pid], was, now, (pid, day, now) in service)
            for pid, points in series.items() for day, was, now in ev.price_changes(start_price.get(pid), points)]


async def _promo_raw(db: AsyncSession, store_id: uuid.UUID, start: datetime, end: datetime,
                     refs: dict[uuid.UUID, ev.ProductRef]) -> list[ev.Raw]:
    out = []
    for r, promo in await db.execute(
        select(PromotionProduct, Promotion).join(Promotion, Promotion.id == PromotionProduct.promotion_id).where(
            Promotion.user_id == store_id, PromotionProduct.product_id.in_(list(refs)),
            PromotionProduct.is_active.is_(True),
            or_(and_(PromotionProduct.first_seen_at >= start, PromotionProduct.first_seen_at < end),
                and_(PromotionProduct.left_at >= start, PromotionProduct.left_at < end)))
    ):
        ref = refs[r.product_id]
        if start <= utc(r.first_seen_at) < end:
            out.append(ev.promo_raw(_day(r.first_seen_at), ev.PROMO_IN, ref, promo.id, promo.title, r.added_automatically))
        if r.left_at is not None and start <= utc(r.left_at) < end:
            out.append(ev.promo_raw(_day(r.left_at), ev.PROMO_OUT, ref, promo.id, promo.title, False))
    return out


async def _stock_raw(db: AsyncSession, store_id: uuid.UUID, start: datetime, end: datetime,
                     refs: dict[uuid.UUID, ev.ProductRef]) -> list[ev.Raw]:
    ids = list(refs)
    base = (select(ProductStock.product_id, ProductStock.warehouse_id, func.max(ProductStock.snapshot_at).label("mx"))
            .join(Warehouse, Warehouse.id == ProductStock.warehouse_id)
            .where(Warehouse.user_id == store_id, ProductStock.product_id.in_(ids), ProductStock.snapshot_at < start)
            .group_by(ProductStock.product_id, ProductStock.warehouse_id).subquery())
    start_stock: dict[uuid.UUID, dict[str, int]] = {}
    for s in (await db.execute(select(ProductStock).join(base, and_(
        ProductStock.product_id == base.c.product_id, ProductStock.warehouse_id == base.c.warehouse_id,
        ProductStock.snapshot_at == base.c.mx)))).scalars():
        start_stock.setdefault(s.product_id, {})[str(s.warehouse_id)] = max(s.present, 0)
    series: dict[uuid.UUID, list] = {}
    for s in (await db.execute(select(ProductStock).join(Warehouse, Warehouse.id == ProductStock.warehouse_id).where(
        Warehouse.user_id == store_id, ProductStock.product_id.in_(ids),
        ProductStock.snapshot_at >= start, ProductStock.snapshot_at < end,
    ).order_by(ProductStock.snapshot_at))).scalars():
        series.setdefault(s.product_id, []).append((_day(s.snapshot_at), str(s.warehouse_id), s.present))
    return [ev.stock_raw(day, kind, refs[pid])
            for pid, points in series.items() for day, kind in ev.stock_changes(start_stock.get(pid, {}), points)]


async def events(db: AsyncSession, store_id: uuid.UUID, date_from: date, date_to: date,
                 product_ids: list[uuid.UUID] | None = None, category_id: int | None = None) -> list[dict]:
    """События периода по дням: цена, вход и выход из акции, «нет остатка», «снова в наличии»."""
    _check(date_from, date_to)
    product_ids = sorted(set(product_ids or []), key=str)
    params = {"from": date_from.isoformat(), "to": date_to.isoformat(), "products": [str(p) for p in product_ids],
              "category": category_id}
    if (hit := await cache.get(store_id, "sales-events", params)) is not None:
        return hit
    products = await _products(db, store_id, product_ids, category_id)
    if products is None:
        products = list((await db.execute(select(Product).where(Product.user_id == store_id))).scalars())
    refs = {p.id: ev.ProductRef(p.id, p.offer_id, p.name) for p in products}
    start, end = _bounds(date_from, date_to)
    raw = [] if not refs else [
        *await _price_raw(db, store_id, start, end, refs), *await _promo_raw(db, store_id, start, end, refs),
        *await _stock_raw(db, store_id, start, end, refs),
    ]
    out = _out([
        {"day": e.day, "kind": e.kind, "title": e.title, "count": e.count, "link": e.link,
         "items": [{"product": {"id": str(r.product.id), "offer_id": r.product.offer_id, "name": r.product.name},
                    "text": r.text, "link": r.link} for r in e.items]}
        for e in ev.by_day(raw)
    ])
    await cache.set(store_id, "sales-events", params, out)
    return out


# ── Excel ──
COLUMNS = [
    Col("Артикул", 24), Col("Название", 40), Col("Заказано, шт.", 11, "int"), Col("Отменено, шт.", 11, "int"),
    Col("Отменено, %", 10, "number"), Col("Возвращено, шт.", 11, "int"), Col("Возвращено, %", 10, "number"),
    Col("Выкуплено, шт.", 11, "int"), Col("Выкуплено, %", 10, "number"), Col("Из них в пути, шт.", 11, "int"),
    Col("Заказано на сумму, ₽", 14, "money"), Col("Средняя цена заказа, ₽", 12, "money"),
    Col("Заказано в прошлом периоде, шт.", 14, "int"), Col("К прошлому периоду, %", 12, "number"),
]


def to_xlsx(data: dict, filter_text: str) -> bytes:
    def num(v):
        return None if v is None else Decimal(v)

    def cells(i: dict) -> list:
        return [i["ordered"], i["cancelled"], num(i["cancel_share"]), i["returned"], num(i["return_share"]), i["bought"],
                num(i["bought_share"]), i["in_transit"], num(i["ordered_sum"]), num(i["avg_price"])]

    rows = [[i["product"]["offer_id"], i["product"]["name"] or "", *cells(i), i["prev_ordered"], num(i["change_pct"])]
            for i in data["items"]]
    fmt = lambda iso: date.fromisoformat(iso).strftime("%d.%m.%Y")  # noqa: E731
    return table_xlsx(
        "Заказы по товарам", COLUMNS, rows,
        total=["Итого", "", *cells(data["totals"]), None, None],
        notes=[
            "Заказы по товарам — как в кабинете Ozon, по дню заказа",
            (f"Период: {fmt(data['date_from'])} – {fmt(data['date_to'])}; прошлый период: "
             f"{fmt(data['previous']['date_from'])} – {fmt(data['previous']['date_to'])}."),
            f"Товары: {filter_text}.",
            (f"Дней с загруженными отправлениями: {data['days']} (в прошлом периоде: {data['prev_days']}). Дни без "
             "данных — пропуски, а не ноль."),
            ("Заказано — все заказанные штуки, вместе с отменёнными. Отменено — отменённые отправления (до отправки и "
             "после: в пути, не забрали). Возвращено — покупку из этого заказа вернули (начисление «Возврат выручки» по "
             "номеру отправления). Выкуплено = заказано − отменено − возвращено, как у Ozon: вместе с теми, что ещё едут."),
            ("Суммы — по цене товара в отправлении. К прошлому периоду — заказано сейчас против прошлого периода с "
             "поправкой на дни с данными."),
        ],
    )

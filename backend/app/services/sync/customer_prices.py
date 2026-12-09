"""Цена для покупателя (шаг 4.3b): /v1/product/prices/details — «Цена на сайте» из кабинета Ozon.

Запрос — по SKU магазина пачками до 1000 (лимит Ozon). Метод доступен только с подпиской Premium Pro: без неё Ozon
отказывает (403) — это не ошибка ключа и не ломает синхронизацию товаров (runner ловит OzonAPIError, причина — в журнале
запусков, цена для покупателя — «нет данных»). Снимок — новая строка только при изменении цены для покупателя или
предельной цены (правило 12); исходные поля ответа — в `raw`. Нет поля — None, а не 0. `discount_percent` Ozon пометил
устаревшим: сохраняем как есть, но не опираемся на него — СПП считается от вашей цены (engine/customer_price).
"""
import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.ozon.client import OzonClient
from app.integrations.ozon.errors import OzonAPIError, OzonAuthError
from app.models.customer_price import CustomerPrice
from app.models.product import Product
from app.services.sync.parsing import to_decimal as _dec
from app.services.sync.parsing import to_id as _int
from app.services.sync.parsing import to_str as _str

log = logging.getLogger(__name__)

PRICES_DETAILS_PATH = "/v1/product/prices/details"
SKU_BATCH = 1000  # максимум Ozon: skus [1 .. 1000]
_CENT = Decimal("0.01")
FIELDS = ("customer_price", "currency", "price_limit")  # по ним — «изменилось»
RAW_KEYS = ("customer_price", "price", "discount_percent")


NO_ACCESS = ("Цена для покупателя не загружена: Ozon отдаёт её только магазинам с подпиской Premium Pro "
             "(или у ключа нет доступа к ценам)")


def customer_price_error(e: OzonAPIError) -> str:
    """Причина для журнала запусков простыми словами: отказ в доступе — скорее всего, нет Premium Pro."""
    if isinstance(e, OzonAuthError) or e.status_code == 403:
        return NO_ACCESS
    return f"Цена для покупателя не загружена: {e.message}"


@dataclass
class CustomerPriceStats:
    requested: int = 0  # SKU отправлено в Ozon
    received: int = 0  # строк в ответе
    snapshots: int = 0  # новых снимков

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def _money(obj: Any) -> tuple[Decimal | None, str | None]:
    """{"amount": "545.00", "currency": "RUB"} → (545.00, RUB). Пусто, 0 или не объект — нет данных."""
    if not isinstance(obj, dict):
        return None, None
    amount = _dec(obj.get("amount"), _CENT)
    return (amount if amount is not None and amount > 0 else None), _str(obj.get("currency"), 8)


def attrs(item: dict) -> dict[str, Any]:
    """Строка ответа → поля снимка. Мягко: нет поля или пустой customer_price — None."""
    customer, currency = _money(item.get("customer_price"))
    limit, _ = _money(item.get("price"))
    return {
        "customer_price": customer,
        "currency": currency if customer is not None else None,
        "price_limit": limit,
        "raw": {k: item[k] for k in RAW_KEYS if k in item},
    }


def _same(last: CustomerPrice, new: dict[str, Any]) -> bool:
    def norm(v):
        return Decimal(str(v)) if isinstance(v, (Decimal, int, float)) else v
    return all(norm(getattr(last, f)) == norm(new[f]) for f in FIELDS)


def changed_snapshot(product_id: uuid.UUID, last: CustomerPrice | None, new: dict[str, Any],
                     now: datetime) -> CustomerPrice | None:
    """Новый снимок, если цена изменилась; без изменений — None. Первый снимок без единой цены не пишем: сохранять
    нечего (нет данных и так видно по отсутствию строк). Пропала цена после того, как была, — пишем: это факт."""
    if last is None and new["customer_price"] is None and new["price_limit"] is None:
        return None
    if last is not None and _same(last, new):
        return None
    return CustomerPrice(product_id=product_id, snapshot_at=now, **new)


async def latest(db: AsyncSession, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, CustomerPrice]:
    """Последний снимок цены для покупателя по товарам."""
    if not product_ids:
        return {}
    last = (
        select(CustomerPrice.product_id, func.max(CustomerPrice.snapshot_at).label("mx"))
        .where(CustomerPrice.product_id.in_(product_ids)).group_by(CustomerPrice.product_id).subquery()
    )
    rows = await db.execute(select(CustomerPrice).join(
        last, and_(CustomerPrice.product_id == last.c.product_id, CustomerPrice.snapshot_at == last.c.mx)
    ))
    return {c.product_id: c for c in rows.scalars()}


async def fetch(client: OzonClient, skus: list[int]) -> dict[int, dict]:
    data = await client.request("POST", PRICES_DETAILS_PATH, {"skus": [str(s) for s in skus]})
    items = data.get("prices") if isinstance(data, dict) else None
    return {sku: i for i in items or [] if isinstance(i, dict) and (sku := _int(i.get("sku")))}


async def sync_customer_prices(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> CustomerPriceStats:
    """Цены для покупателя по всем товарам магазина с SKU (архивные — тоже: у Ozon их цена может быть)."""
    stats = CustomerPriceStats()
    products = (await db.execute(
        select(Product).where(Product.user_id == user_id, Product.ozon_sku.is_not(None)).order_by(Product.ozon_sku)
    )).scalars().all()
    by_sku = {p.ozon_sku: p for p in products}
    skus = list(by_sku)
    for start in range(0, len(skus), SKU_BATCH):
        batch = skus[start:start + SKU_BATCH]
        stats.requested += len(batch)
        found = await fetch(client, batch)
        stats.received += len(found)
        now = datetime.now(UTC)
        last = await latest(db, [by_sku[s].id for s in batch])
        for sku in batch:
            if sku not in found:
                continue  # Ozon не прислал строку — ничего не знаем, снимок не пишем
            product = by_sku[sku]
            if (snap := changed_snapshot(product.id, last.get(product.id), attrs(found[sku]), now)) is not None:
                db.add(snap)
                stats.snapshots += 1
        await db.commit()
    log.info("Цена для покупателя: пользователь %s → %s", user_id, stats.as_dict())
    return stats

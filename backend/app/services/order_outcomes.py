"""Чем закончились заказы (шаг 10.8a) — данные из базы для `engine/order_outcomes`, по текущему магазину.

- Заказы — отправления (шаг 5.2) по дню заказа; день вне загруженных отправлений (`posting_syncs`) — нет данных, а не 0.
- Отменено ли после отправки — `cancellation.cancelled_after_ship` из сохранённого ответа Ozon (только у отменённых).
- Возвраты — начисления «Возврат выручки» по номерам отправлений, в любой день после заказа. Одна и та же строка бывает
  и в Ozon API, и в загруженном отчёте: по отправлению, товару и дню берём большее из источников, а не сумму; строки
  скрытых отчётов не берём.
"""
import uuid
from datetime import UTC, date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import accrual_types
from app.engine import order_outcomes as oo
from app.models.accrual import SOURCE_API, Accrual, AccrualType
from app.models.posting import Posting, PostingItem, PostingSync
from app.models.report import Report
from app.services import pnl_data
from app.services.sync.finance import MSK

CHUNK = 500  # номеров отправлений в одном запросе


def _chunks(values: list[str]):
    for i in range(0, len(values), CHUNK):
        yield values[i:i + CHUNK]


async def covered_days(db: AsyncSession, store_id: uuid.UUID, date_from: date, date_to: date) -> set[date]:
    """Дни периода, за которые отправления загружены (с `loaded_from` по день последней синхронизации, по Москве)."""
    out: set[date] = set()
    for s in (await db.execute(select(PostingSync).where(PostingSync.user_id == store_id))).scalars():
        synced = s.synced_at if s.synced_at.tzinfo else s.synced_at.replace(tzinfo=UTC)
        out.update(pnl_data.days_between(max(s.loaded_from, date_from), min(synced.astimezone(MSK).date(), date_to)))
    return out


async def _after_ship(db: AsyncSession, store_id: uuid.UUID, numbers: list[str]) -> set[str]:
    """Отменённые отправления, которые Ozon отменил уже после отправки (в пути или не забрали)."""
    out: set[str] = set()
    for part in _chunks(numbers):
        for number, raw in await db.execute(select(Posting.posting_number, Posting.raw_json).where(
            Posting.user_id == store_id, Posting.posting_number.in_(part),
        )):
            cancellation = (raw or {}).get("cancellation") if isinstance(raw, dict) else None
            if isinstance(cancellation, dict) and cancellation.get("cancelled_after_ship") is True:
                out.add(number)
    return out


async def _returns(db: AsyncSession, store_id: uuid.UUID, numbers: list[str],
                   offer_of_product: dict[uuid.UUID, str]) -> list[oo.Returned]:
    """Возвраты покупок по этим отправлениям: штуки по (отправление, товар, день) — большее из источников."""
    best: dict[tuple[str, str | None, date], int] = {}
    for part in _chunks(numbers):
        res = await db.execute(
            select(Accrual.posting_number, Accrual.product_id, Accrual.offer_id, Accrual.quantity, Accrual.accrual_date,
                   Accrual.source, Accrual.report_id, Accrual.type_name, AccrualType.name_ru, Report.deleted_at)
            .outerjoin(AccrualType, AccrualType.id == Accrual.accrual_type_id)
            .outerjoin(Report, Report.id == Accrual.report_id)
            .where(Accrual.user_id == store_id, Accrual.posting_number.in_(part))
        )
        per_source: dict[tuple, int] = {}
        for number, product_id, offer, qty, day, source, report_id, type_name, name_ru, deleted_at in res.all():
            name = name_ru if source == SOURCE_API else type_name
            if not accrual_types.is_return(name or type_name) or deleted_at is not None:
                continue
            offer = offer or offer_of_product.get(product_id)
            key = (number, offer, day)
            group = (*key, source, report_id)
            per_source[group] = per_source.get(group, 0) + (abs(qty) if qty else 1)
        for (number, offer, day, _source, _report), qty in per_source.items():
            best[(number, offer, day)] = max(best.get((number, offer, day), 0), qty)
    return [oo.Returned(number, offer, qty) for (number, offer, _day), qty in best.items()]


async def load(db: AsyncSession, store_id: uuid.UUID, date_from: date, date_to: date,
               offers: set[str] | None) -> tuple[dict[tuple[date, str | None], oo.Outcome], set[date]]:
    """(день заказа, артикул) → итог и дни периода с загруженными отправлениями. offers — только эти товары."""
    covered = await covered_days(db, store_id, date_from, date_to)
    if not covered:
        return {}, covered
    q = (select(Posting.posting_number, Posting.day, Posting.status, PostingItem.offer_id, PostingItem.product_id,
                PostingItem.quantity, PostingItem.price)
         .join(PostingItem, PostingItem.posting_id == Posting.id)
         .where(Posting.user_id == store_id, Posting.day >= date_from, Posting.day <= date_to))
    if offers is not None:
        q = q.where(PostingItem.offer_id.in_(offers))
    rows = [r for r in (await db.execute(q)).all() if r.day in covered]
    offer_of_product = {r.product_id: r.offer_id for r in rows if r.product_id and r.offer_id}
    cancelled = sorted({r.posting_number for r in rows if oo.is_cancelled(r.status)})
    after_ship = await _after_ship(db, store_id, cancelled)
    alive = sorted({r.posting_number for r in rows if not oo.is_cancelled(r.status)})
    returns = await _returns(db, store_id, alive, offer_of_product)
    items = [oo.Item(r.posting_number, r.day, r.offer_id, r.quantity, r.price, r.status, r.posting_number in after_ship)
             for r in rows]
    return oo.outcomes(items, returns), covered

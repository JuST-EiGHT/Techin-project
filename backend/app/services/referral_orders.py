"""Реферальная программа, шаг 11.8: покупки друзей по отчётам Ozon «Внешний трафик». Код участника — в метке Content
(`ref_<код>`): заказы из отчёта «по заказам», переходы — из отчёта «по источникам трафика». Выкуп — по отправлениям и
начислениям магазина (engine/referral_orders)."""
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import referral as eng
from app.engine import referral_orders as ro
from app.engine.sales import RETURN, REVENUE
from app.integrations.xlsx import traffic as parser
from app.integrations.xlsx.common import norm
from app.models.accrual import Accrual
from app.models.posting import Posting, PostingItem
from app.models.referral import ReferralParticipant
from app.models.traffic import TrafficOrderRow
from app.services import traffic_reports


@dataclass
class Purchase:
    row: TrafficOrderRow
    participant_id: uuid.UUID
    verdict: ro.Verdict


@dataclass
class Stats:
    sessions: int | None = None  # переходы по ссылке — из отчёта «по источникам трафика»; отчёта нет — None
    orders: int = 0
    bought: int = 0
    returned: int = 0
    waiting: int = 0
    unverified: int = 0  # не проверить, не определить, нет в данных
    bought_sum: Decimal = Decimal(0)  # «по предельной цене» выкупленных
    last_order: date | None = None
    purchases: list[Purchase] = field(default_factory=list)


async def _candidates(db: AsyncSession, store_id: uuid.UUID, key: tuple[str, str]) -> list[ro.Candidate]:
    """Заказы магазина, чей номер подходит под видимые цифры: отправления и начисления «выручка» / «возврат выручки»."""
    pattern = f"%{key[0]}-{key[1]}"
    by: dict[str, ro.Candidate] = {}
    for num, day, status, sku in (await db.execute(
            select(Posting.order_number, Posting.day, Posting.status, PostingItem.sku)
            .join(PostingItem, PostingItem.posting_id == Posting.id, isouter=True)
            .where(Posting.user_id == store_id, Posting.order_number.like(pattern)))).all():
        c = by.setdefault(num, ro.Candidate(num))
        c.day, c.status = day, status
        if sku:
            c.skus.add(int(sku))
    for pnum, sku, type_name in (await db.execute(
            select(Accrual.posting_number, Accrual.sku, Accrual.type_name)
            .where(Accrual.user_id == store_id, Accrual.posting_number.like(f"{pattern}%")))).all():
        order = ro.order_of(pnum)
        if not order or not ro.fits(key, order):
            continue
        kind = norm(type_name)
        if kind not in (REVENUE, RETURN):
            continue
        c = by.setdefault(order, ro.Candidate(order))
        if sku:
            c.skus.add(int(sku))
            (c.revenue if kind == REVENUE else c.returned).add(int(sku))
    return list(by.values())


async def purchases(db: AsyncSession, store_id: uuid.UUID) -> dict[uuid.UUID, Stats]:
    """По каждому участнику — переходы, заказы друзей и что с ними. Участники без заказов — с нулями."""
    parts = (await db.scalars(select(ReferralParticipant).where(ReferralParticipant.user_id == store_id))).all()
    by_code = {p.code: p.id for p in parts}
    stats = {p.id: Stats() for p in parts}
    if not parts:
        return stats
    if await traffic_reports.coverage(db, store_id, parser.SOURCES):
        for s in stats.values():
            s.sessions = 0
        for r in await traffic_reports.effective_sources(db, store_id):
            pid = by_code.get(eng.code_of(r.content) or "")
            if pid:
                stats[pid].sessions += r.sessions or 0
    cache: dict[tuple[str, str], list[ro.Candidate]] = {}
    for row in await traffic_reports.effective_orders(db, store_id):
        pid = by_code.get(eng.code_of(row.content) or "")
        if pid is None:
            continue
        key = ro.masked_key(row.order_number)
        if key is not None and key not in cache:
            cache[key] = await _candidates(db, store_id, key)
        v = ro.verdict(row.order_number, row.sku, row.day, cache.get(key, []) if key else [])
        s = stats[pid]
        s.purchases.append(Purchase(row, pid, v))
        s.orders += 1
        s.last_order = max(s.last_order or row.day, row.day)
        if v.status == ro.BOUGHT:
            s.bought += 1
            s.bought_sum += row.amount or Decimal(0)
        elif v.status == ro.RETURNED:
            s.returned += 1
        elif v.status == ro.WAITING:
            s.waiting += 1
        elif v.status in (ro.NOT_FOUND, ro.AMBIGUOUS, ro.NO_NUMBER):
            s.unverified += 1
    return stats

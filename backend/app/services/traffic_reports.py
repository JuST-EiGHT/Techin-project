"""Отчёты Ozon «Внешний трафик» (шаг 11.3, в составе 11.8): загрузка, хранение файла, строки, какие строки действуют.

Тот же файл (sha256) второй раз не сохраняется — «уже загружен». Отчёты за пересекающиеся дни не конфликтуют: за каждый
день действует самый новый загруженный отчёт этого вида, чей период этот день покрывает (строки старых остаются — их
можно вернуть, скрыв новый). Нет данных ≠ 0: дни вне загруженных периодов — «нет данных»."""
import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.xlsx import traffic as parser
from app.integrations.xlsx.common import ReportParseError
from app.models.traffic import TrafficOrderRow, TrafficReport, TrafficSourceRow

MAX_SIZE = 20 * 1024 * 1024
KIND_TITLES = {parser.SOURCES: "по источникам трафика", parser.ORDERS: "по заказам"}


class ReportError(ValueError):
    """Текст — для пользователя."""


class NotFound(Exception):
    pass


def _utc(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


@dataclass
class Uploaded:
    report: TrafficReport
    duplicate: bool


async def upload(db: AsyncSession, store_id: uuid.UUID, filename: str, content: bytes) -> Uploaded:
    if not content:
        raise ReportError("Файл пустой — скачайте отчёт в кабинете Ozon ещё раз")
    if len(content) > MAX_SIZE:
        raise ReportError("Файл больше 20 МБ — выберите период короче")
    sha = hashlib.sha256(content).hexdigest()
    same = await db.scalar(select(TrafficReport).where(
        TrafficReport.user_id == store_id, TrafficReport.file_sha256 == sha, TrafficReport.deleted_at.is_(None)))
    if same is not None:
        return Uploaded(same, True)
    try:
        parsed = parser.parse(content, filename)
    except ReportParseError as exc:
        raise ReportError(str(exc)) from exc
    if parsed.period_start is None:
        raise ReportError("В отчёте нет строк, а в имени файла нет периода — не понять, за какие дни он. Скачайте отчёт "
                          "в кабинете Ozon заново и загрузите, не переименовывая")
    report = TrafficReport(
        user_id=store_id, kind=parsed.kind, filename=filename[:255], period_start=parsed.period_start,
        period_end=parsed.period_end, period_from_name=parsed.period_from_name, has_detail=parsed.has_detail,
        rows_count=len(parsed.orders) + len(parsed.sources), warnings=parsed.warnings[:50] or None, file_sha256=sha,
        file_size=len(content), content=content, uploaded_at=datetime.now(UTC),
    )
    db.add(report)
    await db.flush()
    _store_rows(db, store_id, report.id, parsed)
    await db.commit()
    return Uploaded(report, False)


def _store_rows(db: AsyncSession, store_id: uuid.UUID, report_id: uuid.UUID, parsed: parser.ParsedTraffic) -> None:
    for n, o in enumerate(parsed.orders, start=1):
        db.add(TrafficOrderRow(
            user_id=store_id, report_id=report_id, line_no=n, day=o.day, sku=o.sku, product_name=o.product_name[:500],
            utm_source=o.source[:200], utm_medium=o.medium[:200], campaign=o.campaign[:200], content=o.content[:200],
            term=o.term[:200], kind=o.kind, qty=o.qty, amount=o.amount, amount_no_promo=o.amount_no_promo,
            order_number=(o.order_number or None) and o.order_number[:64],
        ))
    for n, s in enumerate(parsed.sources, start=1):
        db.add(TrafficSourceRow(
            user_id=store_id, report_id=report_id, line_no=n, day=s.day, utm_source=s.source[:200],
            utm_medium=s.medium[:200], campaign=s.campaign[:200], content=s.content[:200], term=s.term[:200],
            page_type=s.page_type[:100], sessions=s.sessions, card_views=s.card_views, cart=s.cart,
            favorites=s.favorites, bounces=s.bounces, duration_s=s.duration_s, session_qty=s.session_qty,
            session_sum=s.session_sum, session_sum_no_promo=s.session_sum_no_promo, window_qty=s.window_qty,
            window_sum=s.window_sum, window_sum_no_promo=s.window_sum_no_promo,
        ))


async def reparse(db: AsyncSession, store_id: uuid.UUID, report_id: uuid.UUID) -> TrafficReport:
    """Перечитать сохранённый файл (после исправления разбора): строки пересоздаются, файл тот же."""
    r = await _one(db, store_id, report_id)
    try:
        parsed = parser.parse(r.content, r.filename)
    except ReportParseError as exc:
        raise ReportError(str(exc)) from exc
    await db.execute(delete(TrafficOrderRow).where(TrafficOrderRow.report_id == r.id))
    await db.execute(delete(TrafficSourceRow).where(TrafficSourceRow.report_id == r.id))
    r.rows_count, r.has_detail = len(parsed.orders) + len(parsed.sources), parsed.has_detail
    r.warnings = parsed.warnings[:50] or None
    _store_rows(db, store_id, r.id, parsed)
    await db.commit()
    return r


async def _one(db: AsyncSession, store_id: uuid.UUID, report_id: uuid.UUID) -> TrafficReport:
    r = await db.get(TrafficReport, report_id)
    if r is None or r.user_id != store_id:
        raise NotFound
    return r


async def reports(db: AsyncSession, store_id: uuid.UUID, include_deleted: bool = False) -> list[TrafficReport]:
    q = select(TrafficReport).where(TrafficReport.user_id == store_id)
    if not include_deleted:
        q = q.where(TrafficReport.deleted_at.is_(None))
    return list((await db.scalars(q.order_by(TrafficReport.uploaded_at.desc()))).all())


async def hide(db: AsyncSession, store_id: uuid.UUID, report_id: uuid.UUID) -> None:
    r = await _one(db, store_id, report_id)
    if r.deleted_at is None:
        r.deleted_at = datetime.now(UTC)
        await db.commit()


async def restore(db: AsyncSession, store_id: uuid.UUID, report_id: uuid.UUID) -> TrafficReport:
    r = await _one(db, store_id, report_id)
    r.deleted_at = None
    await db.commit()
    return r


def owners(items: list[TrafficReport]) -> callable:
    """День → id отчёта, который за него действует: самый новый не скрытый отчёт вида, чей период покрывает день."""
    ordered = sorted((r for r in items if r.deleted_at is None and r.period_start and r.period_end),
                     key=lambda r: _utc(r.uploaded_at), reverse=True)

    def owner(day: date) -> uuid.UUID | None:
        for r in ordered:
            if r.period_start <= day <= r.period_end:
                return r.id
        return None
    return owner


async def effective_orders(db: AsyncSession, store_id: uuid.UUID) -> list[TrafficOrderRow]:
    """Заказы из отчётов «по заказам», которые действуют сейчас (без повторов при пересекающихся периодах)."""
    reps = [r for r in await reports(db, store_id) if r.kind == parser.ORDERS]
    if not reps:
        return []
    owner = owners(reps)
    rows = (await db.scalars(select(TrafficOrderRow).where(
        TrafficOrderRow.report_id.in_([r.id for r in reps])).order_by(TrafficOrderRow.day, TrafficOrderRow.line_no))).all()
    return [r for r in rows if owner(r.day) == r.report_id]


async def effective_sources(db: AsyncSession, store_id: uuid.UUID) -> list[TrafficSourceRow]:
    reps = [r for r in await reports(db, store_id) if r.kind == parser.SOURCES]
    if not reps:
        return []
    owner = owners(reps)
    rows = (await db.scalars(select(TrafficSourceRow).where(
        TrafficSourceRow.report_id.in_([r.id for r in reps])).order_by(TrafficSourceRow.day))).all()
    return [r for r in rows if owner(r.day) == r.report_id]


async def coverage(db: AsyncSession, store_id: uuid.UUID, kind: str) -> tuple[date, date] | None:
    """Самый ранний и самый поздний день, за которые есть отчёт этого вида (дыры между — возможны)."""
    reps = [r for r in await reports(db, store_id) if r.kind == kind and r.period_start]
    if not reps:
        return None
    return min(r.period_start for r in reps), max(r.period_end for r in reps)

"""Запуск синхронизаций с журналом в sync_runs.

Каждый запуск — строка SyncRun: queued → running → success/failed. Одновременно у
пользователя может идти только один запуск каждого вида; «зависший» (воркер упал)
запуск через STALE_AFTER считается проваленным и не блокирует новые.
Ошибки Ozon и любые другие записываются в run.error и наружу не пробрасываются:
сбой у одного пользователя не мешает остальным.
Банк по API (шаг 3.12, kind="bank") — тот же журнал, но без клиента Ozon: токены банков — в подключениях. Поиск
аномалий (шаг 7.1, kind="anomalies") — тоже без клиента: только данные, уже загруженные в сервис.
"""
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.integrations.bank.base import (
    BankAPIError, BankAuthError, BankNetworkError, BankRateLimitError, BankServerError, BankTimeoutError,
)
from app.integrations.ozon.client import OzonClient
from app.integrations.ozon.errors import (
    OzonAPIError, OzonAuthError, OzonNetworkError, OzonNotConfiguredError, OzonRateLimitError, OzonServerError,
    OzonTimeoutError,
)
from app.integrations.ozon.factory import get_ozon_client
from app.models.sync_run import ACTIVE_STATUSES, FAILED, QUEUED, RUNNING, SUCCESS, SyncRun
from app.services.pnl_cache import cache
from app.services import storage_report
from app.services.sync.categories import refresh as sync_categories
from app.services.sync.customer_prices import customer_price_error, sync_customer_prices
from app.services.sync.discount_tasks import sync_discount_tasks
from app.services.sync.products import sync_products
from app.services.sync.promotions import sync_promotions
from app.services.sync.finance import sync_finance
from app.services.sync.ozon_balance import sync_balance
from app.services.sync.postings import sync_postings
from app.services.sync.stocks import sync_stocks
from app.services.sync.supply_orders import sync_supply_orders

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(minutes=30)
INTERNAL_ERROR = "Внутренняя ошибка синхронизации, попробуйте позже"
OZON_TEXT_MAX = 500


# Причина провала (шаг 10.2) — в run.stats["error_kind"]: по ней окно «Синхронизация» говорит простыми словами, что
# случилось и что сделать (services/sync/overview.py). Текст ошибки — в run.error, как раньше.
NO_KEY, KEY, KEY_ROLE = "no_key", "key", "key_role"
RATE_LIMIT, OZON_DOWN, OZON_REJECTED = "rate_limit", "ozon_down", "ozon_rejected"
BANK_TOKEN, BANK_DOWN, BANK_REJECTED = "bank_token", "bank_down", "bank_rejected"
INTERNAL, INTERRUPTED, QUEUE = "internal", "interrupted", "queue"


def error_kind(e: Exception) -> str:
    if isinstance(e, OzonNotConfiguredError):
        return NO_KEY
    if isinstance(e, OzonAuthError):
        return KEY_ROLE if e.kind in ("no_role", "forbidden") else KEY
    if isinstance(e, OzonRateLimitError):
        return RATE_LIMIT
    if isinstance(e, (OzonServerError, OzonTimeoutError, OzonNetworkError)):
        return OZON_DOWN
    if isinstance(e, OzonAPIError):
        return OZON_REJECTED
    if isinstance(e, BankAuthError):
        return BANK_TOKEN
    if isinstance(e, (BankRateLimitError, BankServerError, BankTimeoutError, BankNetworkError)):
        return BANK_DOWN
    if isinstance(e, BankAPIError):  # отказ всех банков — одна общая ошибка (bank_connections.sync_user)
        return BANK_TOKEN if "токен" in e.message.lower() else BANK_REJECTED
    return INTERNAL


def ozon_error_text(e: OzonAPIError) -> str:
    """Текст ошибки для журнала запусков и интерфейса. Общий отказ Ozon («отклонил запрос (HTTP 400)») сам по себе
    причину не объясняет — добавляем метод и текст Ozon (без ключа: клиент его вырезает)."""
    if type(e) is OzonAPIError and e.ozon_message:
        return f"{e.message} — {e.path}: {e.ozon_message}"[:OZON_TEXT_MAX]
    return e.message

Job = Callable[..., Awaitable[Any]]  # (db, user_id, client, **params) -> stats


async def _products_job(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> dict:
    stats = (await sync_products(db, user_id, client)).as_dict()
    try:  # названия категорий (шаг 10.3): справочник не загрузился — товары всё равно обновлены
        stats.update(await sync_categories(db, user_id, client))
    except OzonAPIError as e:
        await db.rollback()
        log.warning("Категории Ozon у пользователя %s не загружены: %s (%s)", user_id, e.message, e.ozon_message)
        stats["categories_error"] = e.message
    try:  # цена для покупателя (шаг 4.3b): метод только с Premium Pro — его отказ не ломает товары и цены
        stats["customer_prices"] = (await sync_customer_prices(db, user_id, client)).as_dict()
    except OzonAPIError as e:
        await db.rollback()
        log.warning("Цена для покупателя у пользователя %s не загружена: %s (%s)", user_id, e.message, e.ozon_message)
        stats["customer_prices_error"] = customer_price_error(e)
    return stats


async def _stocks_job(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> dict:
    return (await sync_stocks(db, user_id, client)).as_dict()


async def _finance_job(
    db: AsyncSession, user_id: uuid.UUID, client: OzonClient, date_from: str | None = None, date_to: str | None = None
) -> dict:
    period = (date.fromisoformat(date_from), date.fromisoformat(date_to)) if date_from and date_to else (None, None)
    stats = (await sync_finance(db, user_id, client, *period)).as_dict()
    try:  # хранение по товарам (шаг 4.2a): отчёт о размещении не загрузился — начисления всё равно обновлены
        stats["storage"] = await storage_report.sync(db, user_id, client)
    except Exception:  # noqa: BLE001
        await db.rollback()
        log.exception("Отчёт о размещении у пользователя %s не загружен", user_id)
        stats["storage"] = {"error": "не загружен"}
    return stats


async def _balance_job(
    db: AsyncSession, user_id: uuid.UUID, client: OzonClient, date_from: str | None = None, date_to: str | None = None
) -> dict:
    period = (date.fromisoformat(date_from), date.fromisoformat(date_to)) if date_from and date_to else (None, None)
    stats = (await sync_balance(db, user_id, client, *period)).as_dict()
    from app.services.planning import sync_ozon_operations  # выплаты → операции планирования (шаг 3.8), если включено

    stats["planning_operations"] = await sync_ozon_operations(db, user_id)
    return stats


async def _promotions_job(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> dict:
    return (await sync_promotions(db, user_id, client)).as_dict()


async def _postings_job(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> dict:
    return (await sync_postings(db, user_id, client)).as_dict()


async def _supplies_job(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> dict:
    stats = (await sync_supply_orders(db, user_id, client)).as_dict()
    # 10.18a: рекомендованная поставка Ozon по кластерам — бета-метод: его сбой не мешает заявкам, расчёт пойдёт по продажам
    from app.services.sync.supply_orders import fetch_clusters
    from app.services.sync.supply_recs import record_failure, sync_supply_recs

    try:
        try:
            names, _, _ = await fetch_clusters(client)
        except (OzonAuthError, OzonNotConfiguredError):
            raise
        except OzonAPIError:
            names = {}
        stats.update(await sync_supply_recs(db, user_id, client, names))
    except (OzonAuthError, OzonNotConfiguredError):
        raise
    except OzonAPIError as exc:
        await db.rollback()
        await record_failure(db, user_id, ozon_error_text(exc))  # с текстом Ozon — иначе «HTTP 400» без причины
        stats["ozon_recs_failed"] = ozon_error_text(exc)
    return stats


async def _discounts_job(db: AsyncSession, user_id: uuid.UUID, client: OzonClient) -> dict:
    """Заявки на скидку (шаг 4.3a) и сразу — их уведомления: новая заявка и «скоро истекает» не ждут часовой проверки
    аномалий. Сбой уведомлений не отменяет загрузку."""
    stats = (await sync_discount_tasks(db, user_id, client)).as_dict()
    from app.services.anomalies import detect
    from app.services.notifier import after_detect

    try:
        found = await detect(db, user_id, only=("discounts",))
        stats["anomalies"] = {k: found[k] for k in ("created", "resolved", "escalated")}
        stats["telegram"] = await after_detect(db, user_id, found["new_ids"])
    except Exception:  # noqa: BLE001
        await db.rollback()
        log.exception("Заявки на скидку: уведомления для %s не обновлены", user_id)
        stats["anomalies"] = {"error": "не обновлены"}
    return stats


async def _bank_job(db: AsyncSession, user_id: uuid.UUID, connection_id: str | None = None) -> dict:
    from app.services.bank_connections import sync_user

    return await sync_user(db, user_id, connection_id)


async def _anomalies_job(db: AsyncSession, user_id: uuid.UUID) -> dict:
    from app.services.anomalies import detect  # поиск аномалий (шаг 7.1) читает почти все данные — импорт внутри
    from app.services.notifier import after_detect

    stats = await detect(db, user_id)
    try:  # новые — в Telegram (шаг 7.3); сбой отправки не отменяет найденное
        stats["telegram"] = await after_detect(db, user_id, stats["new_ids"])
    except Exception:  # noqa: BLE001
        await db.rollback()
        log.exception("Аномалии: уведомления в Telegram для %s не отправлены", user_id)
        stats["telegram"] = {"error": "не отправлено"}
    return stats


JOBS: dict[str, Job] = {
    "products": _products_job,
    "stocks": _stocks_job,
    "finance": _finance_job,
    "promotions": _promotions_job,
    "balance": _balance_job,
    "bank": _bank_job,
    "postings": _postings_job,
    "supplies": _supplies_job,
    "discounts": _discounts_job,
    "anomalies": _anomalies_job,
}
NO_OZON_CLIENT = {"bank", "anomalies"}  # задачи, которым клиент Ozon не нужен


class SyncAlreadyRunning(Exception):
    pass


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def latest_run(db: AsyncSession, user_id: uuid.UUID, kind: str, status: str | None = None) -> SyncRun | None:
    q = select(SyncRun).where(SyncRun.user_id == user_id, SyncRun.kind == kind)
    if status:
        q = q.where(SyncRun.status == status)
    res = await db.execute(q.order_by(SyncRun.started_at.desc()).limit(1))
    return res.scalar_one_or_none()


async def latest_runs(db: AsyncSession, user_id: uuid.UUID, kinds: list[str]) -> dict[str, tuple[SyncRun | None, SyncRun | None]]:
    """Последний запуск и последний успешный — сразу по всем видам: два запроса вместо двух на каждый вид (статус в шапке
    опрашивается постоянно, на слабом сервере 60 запросов к базе — секунда, жалоба 18.11.2026). Зависший запуск, как в
    active_run, помечается проваленным."""
    out: dict[str, tuple[SyncRun | None, SyncRun | None]] = {k: (None, None) for k in kinds}
    if not kinds:
        return out

    async def newest(only_success: bool) -> dict[str, SyncRun]:
        cond = [SyncRun.user_id == user_id, SyncRun.kind.in_(kinds)]
        if only_success:
            cond.append(SyncRun.status == SUCCESS)
        rank = func.row_number().over(partition_by=SyncRun.kind, order_by=SyncRun.started_at.desc()).label("rn")
        sub = select(SyncRun.id, rank).where(*cond).subquery()
        res = await db.execute(select(SyncRun).join(sub, sub.c.id == SyncRun.id).where(sub.c.rn == 1))
        return {r.kind: r for r in res.scalars()}

    last, success = await newest(False), await newest(True)
    stale = False
    for run in last.values():
        if run.status in ACTIVE_STATUSES and datetime.now(timezone.utc) - _utc(run.started_at) > STALE_AFTER:
            run.status, run.error = FAILED, "Синхронизация прервалась, запустите её снова"
            run.finished_at, run.stats = datetime.now(timezone.utc), {"error_kind": INTERRUPTED}
            stale = True
    if stale:
        await db.commit()
    for k in kinds:
        out[k] = (last.get(k), success.get(k))
    return out


async def active_run(db: AsyncSession, user_id: uuid.UUID, kind: str) -> SyncRun | None:
    run = await latest_run(db, user_id, kind)
    if run is None or run.status not in ACTIVE_STATUSES:
        return None
    if datetime.now(timezone.utc) - _utc(run.started_at) > STALE_AFTER:
        run.status, run.error = FAILED, "Синхронизация прервалась, запустите её снова"
        run.finished_at, run.stats = datetime.now(timezone.utc), {"error_kind": INTERRUPTED}
        await db.commit()
        return None
    return run


async def start_run(db: AsyncSession, user_id: uuid.UUID, kind: str, status: str = QUEUED) -> SyncRun:
    if await active_run(db, user_id, kind):
        raise SyncAlreadyRunning
    run = SyncRun(user_id=user_id, kind=kind, status=status, started_at=datetime.now(timezone.utc))
    db.add(run)
    await db.commit()
    return run


async def fail_run(db: AsyncSession, run: SyncRun, error: str, kind: str | None = None) -> None:
    run.status, run.error, run.finished_at = FAILED, error, datetime.now(timezone.utc)
    if kind:
        run.stats = {"error_kind": kind}
    await db.commit()


async def run_sync(
    kind: str,
    user_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID | None = None,
    params: dict[str, Any] | None = None,
) -> SyncRun | None:
    """Выполняет синхронизацию вида kind. run_id — запуск, созданный API (ручной);
    без него (по расписанию) запуск создаётся здесь. params — аргументы задачи
    (например, период начислений). Возвращает None, если запуск пропущен."""
    job = JOBS[kind]
    async with session_factory() as db:
        if run_id is not None:
            run = await db.get(SyncRun, run_id)
            if run is None or run.status not in ACTIVE_STATUSES:
                log.warning("Запуск синхронизации %s не найден или уже завершён", run_id)
                return None
        else:
            try:
                run = await start_run(db, user_id, kind, status=RUNNING)
            except SyncAlreadyRunning:
                log.info("Синхронизация %s у пользователя %s уже идёт — пропускаем", kind, user_id)
                return None

        run.status = RUNNING
        await db.commit()
        try:
            if kind in NO_OZON_CLIENT:
                stats = await job(db, user_id, **(params or {}))
            else:
                async with await get_ozon_client(user_id, db) as client:
                    stats = await job(db, user_id, client, **(params or {}))
        except BankAPIError as e:
            await db.rollback()
            log.warning("Синхронизация %s у пользователя %s: %s (%s)", kind, user_id, e.message, e.bank_message)
            await fail_run(db, run, e.message, error_kind(e))
            return run
        except OzonAPIError as e:
            await db.rollback()
            log.warning("Синхронизация %s у пользователя %s: %s (%s)", kind, user_id, e.message, e.ozon_message)
            await fail_run(db, run, ozon_error_text(e), error_kind(e))
            return run
        except Exception:  # noqa: BLE001 — любая ошибка одного пользователя не должна ронять остальных
            await db.rollback()
            log.exception("Синхронизация %s у пользователя %s упала", kind, user_id)
            await fail_run(db, run, INTERNAL_ERROR, INTERNAL)
            return run

        run.status, run.stats, run.finished_at = SUCCESS, stats, datetime.now(timezone.utc)
        await db.commit()
        await cache.invalidate(user_id)  # новые цены, остатки, акции, отправления — готовые расчёты магазина устарели
        return run

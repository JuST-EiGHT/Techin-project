"""Команды администратора (шаг 8.4): `python -m app.admin <команда>` в контейнере api.

На сервере — через обёртку: `./scripts/admin.sh <команда>` (README-DEPLOY.md). Почты ещё нет (шаг 8.3a), поэтому
пользователей, пароли и приглашения администратор выдаёт здесь, а передаёт человеку сам (мессенджер, лично).

  create-user EMAIL [--name ИМЯ] [--ask]      создать пользователя; пароль — случайный (или --ask — ввести)
  reset-password EMAIL [--ask]                новый пароль; все сессии пользователя завершаются, блокировка входа снимается
  invite [--email EMAIL] [--note ДЛЯ_КОГО] [--days N]   приглашение на регистрацию: код и ссылка
  invites [--all]                             приглашения: действующие (или все)
  revoke-invite ID|КОД                        отозвать неиспользованное приглашение
  users                                       пользователи
  deactivate EMAIL / activate EMAIL           закрыть / вернуть доступ (данные остаются)
  unblock EMAIL                               снять блокировку входа после неудачных попыток
  resync EMAIL                                загрузить заново из Ozon данные всех магазинов аккаунта (90 дней)
  telegram-check [EMAIL] [--send]             почему не приходят уведомления в Telegram: настройки, связь, бот, чат
  price-check EMAIL АРТИКУЛ                   из чего сложился расчёт цены товара: данные, разбор, начисления 30 и 90 дней
  limit-price-check EMAIL --offer АРТИКУЛ     цена товара и цены в акциях, как их отдаёт Ozon (общая предельная цена)
  cost-floor-check EMAIL                      какие цены сейчас ниже защиты «себестоимость с НДС × 2»: цена, минимальная, в акциях

Действия с пользователем пишутся в audit_log (action admin.*): журнал не меняется и не удаляется.
"""
import argparse
import asyncio
import getpass
import secrets
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.crud import user as crud_user
from app.models.audit import OK
from app.models.invite import Invite
from app.models.user import User
from app.schemas.user import UserCreate
from app.models.user_session import ENDED_ALL, PASSWORD
from app.services import account, login_limit, registration
from app.services.audit import record
from app.services.security import hash_password

USER_ENTITY = "user"
AGENT = "admin-cli"
MODE_TITLES = {
    registration.CLOSED: "closed — регистрации нет, аккаунты создаёт администратор",
    registration.INVITE: "invite — регистрация только по приглашению",
    registration.OPEN: "open — регистрация открыта для всех",
}


class AdminError(Exception):
    """Команда не выполнена — текст для администратора."""


def new_password() -> str:
    return secrets.token_urlsafe(12)  # 16 знаков, ~96 бит


def _audit(db: AsyncSession, user: User, action: str, after: dict | None = None) -> None:
    entry = record(db, user.id, action=f"admin.{action}", entity_type=USER_ENTITY, entity_id=str(user.id), status=OK,
                   after=after)
    entry.user_agent = AGENT


async def _user(db: AsyncSession, email: str) -> User:
    user = await crud_user.get_user_by_email(db, email)
    if user is None:
        raise AdminError(f"Пользователь {email} не найден. Список — команда users")
    return user


def _password(args, ask: Callable[[str], str]) -> tuple[str, bool]:
    """Пароль и показывать ли его: введённый вручную не печатаем."""
    if not args.ask:
        return new_password(), True
    first = ask("Новый пароль (минимум 8 символов): ")
    if len(first) < 8:
        raise AdminError("Пароль: минимум 8 символов")
    if ask("Повторите пароль: ") != first:
        raise AdminError("Пароли не совпадают")
    return first, False


async def create_user(db: AsyncSession, args, out, ask) -> None:
    password, show = _password(args, ask)
    try:
        data = UserCreate(email=args.email, password=password, full_name=args.name)
    except ValidationError as e:
        raise AdminError("Email: некорректный адрес" if "email" in str(e) else str(e)) from e
    if await crud_user.get_user_by_email(db, data.email):
        raise AdminError(f"Пользователь {data.email} уже есть. Новый пароль — команда reset-password")
    user = await crud_user.create_user(db, data)
    user.is_verified = True  # адрес подтвердил администратор
    _audit(db, user, "create_user", {"email": user.email})
    await db.commit()
    out(f"Пользователь создан: {user.email}")
    if show:
        out(f"Пароль: {password}")
        out("Передайте его человеку лично; сменить пароль — меню аккаунта → «Аккаунт».")
    out(f"Вход: {settings.SITE_URL.rstrip('/')}/login")


async def reset_password(db: AsyncSession, args, out, ask) -> None:
    user = await _user(db, args.email)
    password, show = _password(args, ask)
    user.hashed_password = hash_password(password)
    user.tokens_valid_after = registration.utcnow()  # выход на всех устройствах
    _audit(db, user, "reset_password")
    await db.commit()
    await account.end_all(db, user.id, PASSWORD)  # и в списке «Активные сеансы» (шаг 10.26)
    await login_limit.reset_login(user.email)
    out(f"Пароль {user.email} изменён, все его сессии завершены, блокировка входа снята.")
    if show:
        out(f"Новый пароль: {password}")


async def invite(db: AsyncSession, args, out, _ask) -> None:
    if args.email:
        try:
            UserCreate(email=args.email, password="x" * 8)
        except ValidationError as e:
            raise AdminError("Email: некорректный адрес") from e
        if await crud_user.get_user_by_email(db, args.email):
            raise AdminError(f"Пользователь {args.email} уже зарегистрирован")
    days = args.days or settings.INVITE_DAYS
    if days < 1 or days > 90:
        raise AdminError("--days: от 1 до 90")
    item, code = await registration.create_invite(db, email=args.email, note=args.note, days=days)
    out(f"Приглашение создано, действует {days} дн. (до {item.expires_at:%d.%m.%Y %H:%M} UTC), один раз.")
    if item.email:
        out(f"Зарегистрироваться можно только с адресом {item.email}.")
    out(f"Код: {code}")
    out(f"Ссылка: {registration.invite_link(code)}")
    out("Код показан один раз — в базе хранится только его хэш.")
    if settings.registration_mode != registration.INVITE:
        out(f"Внимание: сейчас REGISTRATION_MODE={settings.registration_mode}, приглашение заработает при "
            f"REGISTRATION_MODE=invite в .env.prod (после правки — ./scripts/compose.sh up -d api).")


async def invites(db: AsyncSession, args, out, _ask) -> None:
    rows = (await db.scalars(select(Invite).order_by(Invite.created_at.desc()))).all()
    now = registration.utcnow()
    shown = [i for i in rows if args.all or registration.state(i, now) == registration.ACTIVE]
    out(f"Режим регистрации: {MODE_TITLES[settings.registration_mode]}")
    if not shown:
        out("Действующих приглашений нет." if not args.all else "Приглашений нет.")
        return
    emails = {u.id: u.email for u in (await db.scalars(select(User).where(
        User.id.in_([i.used_by for i in shown if i.used_by])))).all()}
    for i in shown:
        st = registration.state(i, now)
        line = (f"{str(i.id)[:8]}  …{i.code_tail}  {registration.STATE_TITLES[st]:<12}  "
                f"до {i.expires_at:%d.%m.%Y}  {i.email or 'любой email'}")
        if i.note:
            line += f"  ({i.note})"
        if i.used_by in emails:
            line += f"  → {emails[i.used_by]}"
        out(line)


async def revoke_invite(db: AsyncSession, args, out, _ask) -> None:
    target = args.target.strip()
    found = await registration.find_invite(db, target)
    if found is None and len(target) >= 6:
        rows = (await db.scalars(select(Invite))).all()
        matches = [i for i in rows if str(i.id).startswith(target.lower())]
        if len(matches) > 1:
            raise AdminError("Под это начало id подходит несколько приглашений — укажите id длиннее")
        found = matches[0] if matches else None
    if found is None:
        raise AdminError("Приглашение не найдено: укажите id из списка invites или сам код")
    st = registration.state(found)
    if st != registration.ACTIVE:
        raise AdminError(f"Приглашение уже {registration.STATE_TITLES[st]} — отзывать нечего")
    await registration.revoke(db, found.id)
    out(f"Приглашение {str(found.id)[:8]} (…{found.code_tail}) отозвано.")


async def users(db: AsyncSession, _args, out, _ask) -> None:
    rows = (await db.scalars(select(User).where(User.owner_id.is_(None)).order_by(User.created_at))).all()
    extra = dict((await db.execute(  # дополнительные магазины (шаг 8.4b) — строки без входа, в список людей не входят
        select(User.owner_id, func.count()).where(User.owner_id.is_not(None)).group_by(User.owner_id)
    )).all())
    out(f"Режим регистрации: {MODE_TITLES[settings.registration_mode]}")
    out(f"Пользователей: {len(rows)}")
    for u in rows:
        state = "активен" if u.is_active else "доступ закрыт"
        shops = f"  магазинов: {1 + extra[u.id]}" if extra.get(u.id) else ""
        out(f"{u.email:<40} {u.full_name or '—':<25} с {u.created_at:%d.%m.%Y}  {state}{shops}")


async def _set_active(db: AsyncSession, args, out, active: bool) -> None:
    user = await _user(db, args.email)
    if user.is_active == active:
        out(f"{user.email}: уже {'активен' if active else 'доступ закрыт'}.")
        return
    user.is_active = active
    if not active:
        user.tokens_valid_after = registration.utcnow()
    _audit(db, user, "activate" if active else "deactivate")
    await db.commit()
    if not active:
        await account.end_all(db, user.id, ENDED_ALL)
    out(f"{user.email}: доступ {'возвращён' if active else 'закрыт, сессии завершены; данные сохранены'}.")


async def deactivate(db: AsyncSession, args, out, _ask) -> None:
    await _set_active(db, args, out, False)


async def activate(db: AsyncSession, args, out, _ask) -> None:
    await _set_active(db, args, out, True)


async def unblock(db: AsyncSession, args, out, _ask) -> None:
    user = await _user(db, args.email)
    await login_limit.reset_login(user.email)
    out(f"Блокировка входа для {user.email} снята.")


RESYNC_KINDS = ("products", "stocks", "promotions", "postings", "supplies", "discounts", "finance", "balance")


async def resync(db: AsyncSession, args, out, _ask) -> None:
    """Каждому работающему магазину аккаунта с ключом — загрузка из Ozon заново: товары (которых нет в кабинете —
    в архив), остатки, акции, отправления; начисления и баланс у Ozon — за 90 дней с заменой строк API (копии данных
    Ozon; отчёты XLSX, себестоимость, планирование не затрагиваются). Нужна после разделения ключей по магазинам (8.4b),
    когда данные двух кабинетов уже смешались."""
    from app.api.v1.sync import QueueUnavailable, queue_sync
    from app.crud.credential import has_active
    from app.services import stores
    from app.services.sync.finance import BACKFILL_DAYS, today_msk
    from app.services.sync.runner import SyncAlreadyRunning

    user = await _user(db, args.email)
    names = await stores.names(db, user.id)
    today = today_msk()
    period = {"date_from": (today - timedelta(days=BACKFILL_DAYS - 1)).isoformat(), "date_to": today.isoformat()}
    for store in await stores.stores_of(db, user, active_only=True):
        if not await has_active(db, store.id):
            out(f"«{names[store.id]}»: нет действующего ключа Ozon — пропущен.")
            continue
        done = []
        for kind in RESYNC_KINDS:
            try:
                await queue_sync(db, store.id, kind, period if kind in ("finance", "balance") else None)
                done.append(kind)
            except SyncAlreadyRunning:
                out(f"«{names[store.id]}»: {kind} уже загружается — повторите команду позже.")
            except QueueUnavailable as e:
                raise AdminError(f"Очередь задач недоступна: {e}") from e
        out(f"«{names[store.id]}»: в очереди — {', '.join(done) or 'ничего'}.")


async def supply_recs_check(db: AsyncSession, args, out, _ask) -> None:
    """Что Ozon отвечает на рекомендации поставок (правки 18.11, 19.11): для каждого магазина аккаунта — одни и те же
    товары (`--offer` — свои артикулы, иначе первые `--limit`) разными запросами «товар → кластеры» и «кластер → товары»:
    строк, с рекомендацией > 0, сумма, кластеры (совпадают ли с кластерами складов), первые рекомендации, поля ответа и
    первая строка как есть. Только чтение: в базу ничего не пишет, ключ не показывает."""
    from decimal import Decimal

    from sqlalchemy import select

    from app.crud.credential import has_active
    from app.engine.supply_planner import SUPPLY
    from app.integrations.ozon.errors import OzonAPIError
    from app.integrations.ozon.factory import get_ozon_client
    from app.models.product import Product
    from app.models.warehouse import Warehouse
    from app.services import stores, supply
    from app.services.sync import supply_recs
    from app.services.sync.finance import today_msk
    from app.services.sync.supply_orders import fetch_clusters
    from app.services.user_settings import get_settings, supply_ozon_days

    user = await _user(db, args.email)
    store_names = await stores.names(db, user.id)
    for store in await stores.stores_of(db, user, active_only=True):
        title = f"«{store_names.get(store.id) or store.store_name or store.id}»"
        if not await has_active(db, store.id):
            out(f"{title}: нет действующего ключа Ozon — пропущен.")
            continue
        catalog = list((await db.execute(select(Product).where(Product.user_id == store.id))).scalars())
        offers = {p.ozon_sku: p.offer_id for p in catalog if p.ozon_sku}
        wanted: set[str] = set()
        if args.offer:
            wanted = {o.strip().lower() for o in args.offer}
            skus = sorted(p.ozon_sku for p in catalog if p.ozon_sku and p.offer_id.lower() in wanted)
            missing = wanted - {p.offer_id.lower() for p in catalog if p.ozon_sku}
            if missing:
                out(f"{title}: нет в каталоге (или без SKU): {', '.join(sorted(missing))}")
        else:
            skus = sorted(p.ozon_sku for p in catalog if p.ozon_sku and not p.is_archived)[:args.limit]
        if not skus:
            out(f"{title}: нет товаров для запроса — пропущен.")
            continue
        ours = {w.macrolocal_cluster_id: w.cluster_name for w in (await db.execute(
            select(Warehouse).where(Warehouse.user_id == store.id, Warehouse.type == "FBO"))).scalars()
            if w.macrolocal_cluster_id}
        days = supply_ozon_days(await get_settings(db, store.id))
        out(f"{title}: товаров в запросе {len(skus)}, срок рекомендации {days} дн., кластеров у складов {len(ours)}")
        async with await get_ozon_client(store.id, db) as client:
            try:
                cluster_names, _, _ = await fetch_clusters(client)
            except OzonAPIError:
                cluster_names = {}
            report = await supply_recs.probe(client, today_msk(), skus, days, sorted(set(cluster_names) | set(ours)))
        for variant, r in report.items():
            if "error" in r:
                out(f"  {variant}: ошибка — {r['error']}")
                continue
            known = sum(1 for c in r["clusters"] if c in ours)
            out(f"  {variant}: строк {r['rows']}, с рекомендацией {r['positive']} (всего {r['total']} шт.), кластеров "
                f"{len(r['clusters'])} — из них у ваших складов {known}")
            for sku, cluster, qty in r["top"]:
                out(f"    {offers.get(sku, sku)} → кластер {cluster} {cluster_names.get(cluster) or ours.get(cluster) or ''}: {qty} шт.")
            out(f"    поля metrics: {', '.join(r['metric_keys']) or '—'}")
            if r["sample"]:
                out(f"    первая строка: {r['sample']}")
        # 21.11: что сервис показывает в «Поставках» по данным последней загрузки — сверить построчно с кабинетом Ozon
        data = await supply.report(db, store.id, await supply.load_params(db, store.id))
        lines = [i for i in data["items"] + data["rest"] if i["kind"] == SUPPLY
                 and ((i.get("ozon_recommended") or 0) > 0 or i["to_order"] > 0)
                 and (not args.offer or i["product"]["offer_id"].lower() in wanted)]
        lines.sort(key=lambda i: (i["destination"]["name"], i["product"]["offer_id"]))
        out(f"  Сверка с кабинетом (по последней загрузке; Ozon советует — из Ozon или «по формуле»: продажи в день × "
            f"{days} × 1,2 − остаток − в пути): строк {len(lines)}")
        out("    артикул | кластер | продажи в день | остаток | в пути | Ozon советует | везём")
        for i in lines[:max(args.limit, 50)]:
            rec = i.get("ozon_recommended")
            shown = "—" if rec is None else f"{rec}{' по формуле' if i.get('ozon_estimated') else ''}"
            rate = format(Decimal(str(i["avg_daily"] or 0)).normalize(), "f")
            out(f"    {i['product']['offer_id']} | {i['destination']['name']} | {rate} | {i['stock']} | "
                f"{i['in_transit']} | {shown} | {i['to_order']}")


PRICE_CHECK_FIELDS = (
    ("qty", "продано, шт."), ("not_bought", "невыкуплено, шт."), ("returned_qty", "возвращено, шт."),
    ("revenue", "выручка"), ("sales", "продажи (выручка + баллы + партнёры)"),
    ("full_sales", "продажи по полной цене, до скидки Ozon"), ("commission", "комиссия"),
    ("logistics", "логистика"), ("returns", "возвраты и невыкупы"), ("ads", "реклама"), ("storage", "хранение"),
    ("other", "прочее"), ("removal", "из них вывоз со склада"), ("total", "начислено Ozon"), ("cost", "себестоимость проданного"), ("profit", "прибыль"),
    ("margin", "маржа, %"),
)
def _plain(value):
    """Числа и словари — как в JSON-ответе API, без Decimal('…')."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_plain(v)}" for k, v in value.items()) + "}"
    return "—" if value is None else str(value)


PRICE_CHECK_LINES = ("price", "commission", "acquiring", "ad", "extra", "logistics", "returns", "storage", "other",
                     "cost", "writeoff", "vat", "income_tax", "profit")


async def price_check(db: AsyncSession, args, out, _ask) -> None:
    """Из чего сложился расчёт цены товара (правка 14.12.2026: «в расчёте цены каждая продажа в минус, а юнит-экономика
    в плюс»): входные данные расчёта и откуда они, разбор при текущей цене с «?» каждой строки, окно начислений и
    выкуп, «Прибыль по товарам» товара за 30 дней как на странице товара и за окна расчёта (30 и 90 дней), исходные
    строки начислений товара за 90 дней. Только чтение: в базу ничего не пишет, в Ozon не ходит."""
    from datetime import timedelta

    from app.models.product import Product
    from app.services import pricing, product_pnl, profit_analytics, stores
    from app.services.pnl_service import PnLRequest
    from app.services.sync.finance import today_msk

    user = await _user(db, args.email)
    store_names = await stores.names(db, user.id)
    wanted = args.offer.strip().lower()
    today = today_msk()
    found = False
    for store in await stores.stores_of(db, user, active_only=True):
        product = (await db.execute(select(Product).where(
            Product.user_id == store.id, func.lower(Product.offer_id) == wanted))).scalars().first()
        if product is None:
            continue
        found = True
        out(f"Магазин «{store_names.get(store.id) or store.store_name or store.id}», товар {product.offer_id} "
            f"(SKU {product.ozon_sku}), {product.name or ''}")
        out(f"Сегодня (МСК): {today.isoformat()}")

        ctx = await pricing.load(db, store.id, [product])
        snap = ctx.prices.get(product.id)
        if snap is not None:
            out(f"Последний снимок цен Ozon ({snap.snapshot_at:%Y-%m-%d %H:%M}): цена {snap.price}, до скидки "
                f"{snap.old_price}, с акциями продавца {snap.marketing_price}, комиссия FBO {snap.commission_pct} %, "
                f"эквайринг {snap.acquiring} ₽")
        data = pricing.calculate(ctx, product)
        inputs, result = data["inputs"], data["result"]
        out("")
        out("1. Входные данные расчёта цены и откуда они")
        for key in ("cost", "supplier_vat", "commission_pct", "acquiring_pct", "ad_pct", "logistics", "returns",
                    "storage", "other", "extra_pct", "target_margin_pct", "price"):
            source = inputs["sources"].get(key) or (inputs["logistics_text"] if key == "logistics" else "")
            out(f"   {key}: {inputs[key]}" + (f" — {source}" if source else ""))
        out(f"   налог: {data['tax']['title']}; {' '.join(data['tax']['notes'])}".rstrip("; "))
        out(f"   своё у товара: {_plain(inputs['saved'])}; для всех товаров: {_plain(inputs['for_all'])}; доп. % магазина: "
            f"{inputs['shop_extra_pct']}; минимальная прибыль: {ctx.min_profit}")
        out(f"   факт (окно): {_plain(inputs['facts'])}")
        if data["missing"]:
            out(f"   не хватает: {'; '.join(data['missing'])}")
        f = ctx.facts.get(product.offer_id)
        if f is not None and f.trips is not None and f.per_sale is not None:
            t, ps = f.trips, f.per_sale
            out(f"   окно {f.days} дн.: продано {t.sold}, невыкуп {t.not_bought}, возврат {t.returned}; доставка туда "
                f"{t.forward} ₽ (вывоз со склада {f.removal} ₽ не считаем), обратно {t.back} ₽; хранение по отчёту {f.storage_total} (на продажу {f.storage}"
                f"{f', потолок {f.storage_cap_days} дн.' if f.storage_cap_days else ''}); реклама товара "
                f"{f.ads_pct} % его продаж")
            out(f"   на одну продажу: логистика {ps.logistics}, возвраты {ps.returns}; за отправку {ps.per_trip}, за "
                f"невыкуп {ps.per_back}{' (средний по магазину)' if ps.per_back_shop else ''}; выкуп в расчёте "
                f"{ps.buyout:.3f}, свой {ps.own_buyout:.3f}, магазина {ps.shop_buyout}; смешан с магазином: "
                f"{'да' if ps.smoothed else 'нет'}")
        share, how = ctx.income_share_for(product.offer_id)
        out(f"   доход для налога: {share * 100:.1f} % вашей цены — {how} (продаж товара с 1.12.2026 с ценой в заказе: "
            f"{f.income_qty if f else 0})")
        sf = ctx.shop_facts
        out(f"   магазин за {sf.days} дн.: продано {sf.qty}, возвраты на шт. {sf.returns}, хранение на шт. {sf.storage}, "
            f"реклама {sf.ads_pct} % (из неё без товара {sf.unattributed_ads_pct} %), хранение по отчёту: "
            f"{'да' if sf.storage_by_report else 'нет'}")
        out("")
        out("2. Разбор при текущей цене (как в «Расчёте цены»)")
        if result is None:
            out("   расчёта нет — не хватает данных (см. выше)")
        else:
            out(f"   минимальная {result['min_price']} {result['min_error'] or ''}; целевая {result['target_price']} "
                f"{result['target_error'] or ''}; с минимальной прибылью {result['floor_price']}")
            cur = result["current"] or {}
            for key in PRICE_CHECK_LINES:
                if cur.get(key) is None or (cur[key] == 0 and key not in ("price", "profit")):
                    continue
                out(f"   {key}: {cur[key]}" + (f"  ? {result['explain'][key]}" if key in result["explain"] else ""))
            out(f"   маржа: {cur.get('margin')} %")

        windows = (("как на странице товара", today - timedelta(days=29), today),
                   ("окно расчёта 30 дн.", today - timedelta(days=30), today - timedelta(days=1)),
                   ("окно расчёта 90 дн.", today - timedelta(days=90), today - timedelta(days=1)))
        out("")
        out("3. «Прибыль по товарам» этого товара")
        for title, lo, hi in windows:
            pnl = await product_pnl.compute(db, store.id, PnLRequest(lo, hi))
            item = next((i for i in pnl["items"] if i["offer_id"].lower() == wanted), None)
            out(f"   {title} ({lo.isoformat()} — {hi.isoformat()}), источник {pnl['data_source']}:")
            if item is None:
                out("      строк начислений по товару нет")
                continue
            out("      " + "; ".join(f"{name}: {item.get(key)}" for key, name in PRICE_CHECK_FIELDS))
            out(f"      по статьям: {_plain(item['by_type'])}")
            out(f"      на 1 шт.: {_plain(item['per_unit'])}")
        lo, hi = today - timedelta(days=90), today - timedelta(days=1)
        lines = await profit_analytics.product_lines(db, store.id, lo, hi, product.offer_id)
        out("")
        out(f"4. Строки начислений товара за {lo.isoformat()} — {hi.isoformat()}: {lines['count']}, итого {lines['total']}")
        out("   дата | статья | группа | сумма | шт. | отправление | как отнесено")
        for ln in lines["lines"]:
            how = "доля хранения по отчёту" if ln["by_report"] else ("по отправлению" if ln["via_posting"] else "")
            out(f"   {ln['day']} | {ln['type_name']} | {ln['group']} | {ln['amount']} | {ln['quantity'] or ''} | "
                f"{ln['posting_number'] or ''} | {how}")
    if not found:
        raise AdminError(f"товара с артикулом {args.offer} нет ни в одном магазине аккаунта")


TG_HINT_NETWORK = (
    "Сервер не достаёт до Telegram (сеть хостинга или блокировка). Бот ждёт и пробует снова сам, но пока связи нет — "
    "уведомления не уходят. Что можно сделать: спросить хостинг, открыт ли доступ к api.telegram.org; или указать свой "
    "сервер Bot API / пересылку запросов за рубежом в TELEGRAM_API_URL (docs/TELEGRAM.md, «Сервер не достаёт до Telegram»)."
)


async def telegram_check(db: AsyncSession, args, out, _ask) -> None:
    """Почему не приходят уведомления в Telegram (правка 07.12.2026): настройки сервера, связь с Telegram, бот (токен,
    имя, непрочитанные сообщения), привязка чата аккаунта и последние отправки. Только чтение, токен не показывает;
    `--send` — тестовое сообщение в чат аккаунта (запись в журнал отправок, как кнопка «Отправить тестовое»)."""
    import re
    from datetime import UTC, datetime

    import httpx
    from telegram import Bot
    from telegram.error import InvalidToken, NetworkError, TelegramError

    from app.integrations.telegram import redact
    from app.models.notification import (
        FAILED,
        PENDING,
        SENT,
        NotificationLog,
        NotificationSettings,
    )
    from app.services import notifier, stores

    problems: list[str] = []
    token, name = settings.TELEGRAM_BOT_TOKEN.strip(), settings.TELEGRAM_BOT_USERNAME.strip().lstrip("@")
    base = (settings.TELEGRAM_API_URL or "https://api.telegram.org/bot").rstrip("/")
    out("1. Настройки сервера (.env.prod)")
    if not token:
        out("   TELEGRAM_BOT_TOKEN: не задан")
        problems.append("Впишите TELEGRAM_BOT_TOKEN и TELEGRAM_BOT_USERNAME в .env.prod (README-DEPLOY.md, раздел 6) и "
                        "выполните ./scripts/compose.sh up -d")
    elif not re.fullmatch(r"\d{5,}:[\w-]{30,}", token):
        out("   TELEGRAM_BOT_TOKEN: задан, но не похож на токен BotFather (цифры, двоеточие, 35 знаков)")
        problems.append("Скопируйте токен из @BotFather заново целиком — без пробелов и кавычек")
    else:
        out("   TELEGRAM_BOT_TOKEN: задан")
    out(f"   TELEGRAM_BOT_USERNAME: {name or 'не задан — на сайте не будет кнопки «Открыть бота»'}")
    out(f"   SITE_URL: {settings.SITE_URL or 'не задан — в сообщениях не будет ссылок на сайт'}")
    host = httpx.URL(base).copy_with(path="/", query=None, fragment=None)
    out(f"   Адрес Telegram: {host.host}" + ("" if settings.TELEGRAM_API_URL else " (обычный)"))
    if token and not name:
        problems.append("Впишите TELEGRAM_BOT_USERNAME (имя бота без @) в .env.prod — без него на сайте нет кнопки "
                        "«Открыть бота»")

    out("2. Связь с Telegram с этого сервера")
    reachable = False
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.get(host)
        reachable = True
        out(f"   {host.host}: отвечает (HTTP {r.status_code})")
    except httpx.HTTPError as e:
        out(f"   {host.host}: не отвечает за 10 с ({type(e).__name__})")
        problems.append(TG_HINT_NETWORK)

    out("3. Бот")
    if token and reachable:
        bot = Bot(token, base_url=settings.TELEGRAM_API_URL) if settings.TELEGRAM_API_URL else Bot(token)
        try:
            async with bot:
                me = await bot.get_me()
                hook = await bot.get_webhook_info()
            out(f"   Telegram принял токен: бот @{me.username}")
            if name and name.lower() != (me.username or "").lower():
                out(f"   TELEGRAM_BOT_USERNAME = {name}, а токен — от @{me.username}")
                problems.append(f"Впишите TELEGRAM_BOT_USERNAME={me.username}: кнопка «Открыть бота» ведёт не на того бота")
            if hook.url:  # сервис bot при запуске снимает webhook: он есть — бот не запущен или токен у кого-то ещё
                out("   У бота задан webhook — сообщения уходят не в сервис bot"
                    + (f" (ошибка webhook: {redact(hook.last_error_message)})" if hook.last_error_message else ""))
                problems.append("Токен бота подключён ещё где-то (другой сервис или второй запуск): Telegram отдаёт "
                                "сообщения кому-то одному. Отключите там или выпустите новый токен в @BotFather")
            if hook.pending_update_count:
                out(f"   Непрочитанных ботом сообщений: {hook.pending_update_count}")
                problems.append("Боту пишут, а он не читает — сервис bot не запущен или не достаёт до Telegram: "
                                "./scripts/compose.sh ps bot и ./scripts/compose.sh logs --tail 50 bot")
            else:
                out("   Непрочитанных сообщений нет — бот (если запущен) получает их")
        except InvalidToken:
            out("   Telegram не принял токен")
            problems.append("Токен недействителен (бота удалили или токен перевыпустили): новый — @BotFather → /mybots → "
                            "бот → API Token; впишите в .env.prod и ./scripts/compose.sh up -d")
        except NetworkError as e:
            out(f"   Telegram не ответил: {redact(str(e))}")
            problems.append(TG_HINT_NETWORK)
        except TelegramError as e:
            out(f"   Ошибка Telegram: {redact(str(e))}")
    else:
        out("   не проверить: " + ("нет токена" if not token else "нет связи с Telegram"))

    out("4. Подключённые чаты")
    q = select(NotificationSettings)
    if args.email:
        user = await _user(db, args.email)
        q = q.where(NotificationSettings.user_id == await stores.account_id(db, user.id))
    rows = list((await db.execute(q)).scalars())
    emails = dict((await db.execute(select(User.id, User.email).where(User.id.in_([r.user_id for r in rows]))))
                  .all()) if rows else {}
    linked = [r for r in rows if r.chat_id]
    if not linked:
        out("   ни один аккаунт не подключил Telegram" + (f" ({args.email})" if args.email else ""))
        if token:
            problems.append("Подключите чат на сайте: меню аккаунта → «Интеграции» → «Telegram» → «Подключить Telegram» "
                            "→ «Открыть бота» → «Запустить»")
    since = datetime.now(UTC) - timedelta(days=7)
    for r in linked:
        who = emails.get(r.user_id, r.user_id)
        state = "бот заблокирован или остановлен в Telegram" if r.blocked_at else "подключён"
        out(f"   {who}: {state}, с {r.linked_at:%d.%m.%Y}" if r.linked_at else f"   {who}: {state}")
        if r.blocked_at:
            problems.append(f"{who}: откройте бота в Telegram и нажмите «Запустить» (или подключите заново)")
        ids = await stores.store_ids(db, r.user_id)
        counts = dict((await db.execute(select(NotificationLog.status, func.count()).where(
            NotificationLog.user_id.in_(ids), NotificationLog.created_at >= since)
            .group_by(NotificationLog.status))).all())
        out(f"     за 7 дней: отправлено {counts.get(SENT, 0)}, не отправлено {counts.get(FAILED, 0)}, "
            f"ждут отправки {counts.get(PENDING, 0)}")
        if not counts:
            out("     за 7 дней в Telegram ничего не ставилось — что присылать: «Аккаунт → Уведомления»")
        last_error = await db.scalar(select(NotificationLog.error).where(
            NotificationLog.user_id.in_(ids), NotificationLog.status == FAILED, NotificationLog.error.is_not(None))
            .order_by(NotificationLog.created_at.desc()).limit(1))
        if last_error:
            out(f"     последняя ошибка отправки: {redact(last_error)}")
        if counts.get(PENDING) and not counts.get(SENT):
            problems.append(f"{who}: сообщения ждут отправки — проверьте, что запущены worker и beat: "
                            "./scripts/compose.sh ps (отправка — раз в 5 минут, тихие часы — позже)")
        if args.send and token and reachable:
            try:
                await notifier.send_test(db, r.user_id)
                out("     тестовое сообщение отправлено — проверьте Telegram")
            except notifier.NotifyError as e:
                out(f"     тестовое сообщение не ушло: {e}")
                problems.append(f"{who}: {e}")

    out("Итог")
    if not problems:
        out("   Всё в порядке. Если сообщений всё равно нет — проверьте, что сервис bot и worker запущены: "
            "./scripts/compose.sh ps; что присылать — «Аккаунт → Уведомления».")
    for i, p in enumerate(dict.fromkeys(problems), 1):
        out(f"   {i}. {p}")


async def cost_floor_check(db: AsyncSession, args, out, _ask) -> None:
    """Какие цены товаров сейчас ниже защиты «себестоимость с НДС × 2» (решение владельца 18.12.2026, было × 1,05):
    ваша цена, минимальная цена Ozon и цены в акциях, где товар участвует. Ниже защиты сервис больше не даст ни
    поменять цену, ни войти в акцию, ни одобрить заявку на скидку. Только чтение: в базу не пишет, в Ozon не ходит."""
    from app.models.product import Product
    from app.models.promotion import Promotion, PromotionProduct
    from app.schemas.sync import utc
    from app.services import price_safety, stores
    from app.services.sync.finance import today_msk

    user = await _user(db, args.email)
    names = await stores.names(db, user.id)
    today = today_msk()
    now = datetime.now(UTC)
    out(f"Защита: цена не ниже себестоимости с НДС × {price_safety.COST_FLOOR}. Сегодня (МСК): {today.isoformat()}")
    for store in await stores.stores_of(db, user, active_only=True):
        products = list((await db.execute(select(Product).where(
            Product.user_id == store.id, Product.is_archived.is_(False)).order_by(Product.offer_id))).scalars())
        snaps = await price_safety.latest_prices(db, [p.id for p in products])
        history = await price_safety.load_cost_history(db, store.id)
        vat_default = await price_safety.supplier_vat_multiplier(db, store.id, today)
        promos: dict = {}
        for row, promo in (await db.execute(
                select(PromotionProduct, Promotion).join(Promotion, Promotion.id == PromotionProduct.promotion_id)
                .where(Promotion.user_id == store.id, PromotionProduct.is_active.is_(True),
                       PromotionProduct.left_at.is_(None)))).all():
            if promo.date_to is None or utc(promo.date_to) > now:
                promos.setdefault(row.product_id, []).append((promo.title, row.action_price))
        below, no_cost, ok = [], [], 0
        for p in products:
            record = history.record_at(p.offer_id, today)
            if record is None:
                no_cost.append(p.offer_id)
                continue
            vat = record.vat_multiplier if record.vat_multiplier is not None else vat_default
            floor = price_safety.cost_floor(record.cost_price * vat)
            snap = snaps.get(p.id)
            found = []
            for what, value in (("цена", snap.price if snap else None), ("минимальная", snap.min_price if snap else None)):
                if value and value > 0 and value < floor:
                    found.append(f"{what} {value}")
            for title, value in promos.get(p.id, []):
                if value and value > 0 and value < floor:
                    found.append(f"в акции «{title}» {value}")
            if found:
                below.append(f"   {p.offer_id}: защита {floor} (себестоимость {record.cost_price} × НДС {vat} × "
                             f"{price_safety.COST_FLOOR}) — " + "; ".join(found))
            else:
                ok += 1
        out("")
        out(f"Магазин «{names.get(store.id) or store.store_name or store.id}»: товаров {len(products)}, не ниже защиты "
            f"{ok}, ниже — {len(below)}, без себестоимости — {len(no_cost)}")
        for line in below:
            out(line)
        if no_cost:
            out("   без себестоимости (цену и акции сервис не даст менять — правило 5): " + ", ".join(no_cost[:30])
                + (f" и ещё {len(no_cost) - 30}" if len(no_cost) > 30 else ""))


async def limit_price_check(db: AsyncSession, args, out, _ask) -> None:
    """Одна ли у товара предельная цена на все бустинги (шаг 9.2b, этап 0): цена товара и товар в каждой акции — прямо
    из Ozon, поля как есть, и сводка. Только чтение: в базу не пишет, в Ozon ничего не меняет, ключ не показывает."""
    import json

    from app.crud.credential import has_active
    from app.engine.limit_price import is_common_price
    from app.integrations.ozon.errors import OzonAPIError
    from app.integrations.ozon.factory import get_ozon_client
    from app.models.product import Product
    from app.services import stores
    from app.services.sync import products as products_sync
    from app.services.sync import promotions as promotions_sync
    from app.services.sync.parsing import to_id

    money = promotions_sync.money
    user = await _user(db, args.email)
    names = await stores.names(db, user.id)
    wanted = {o.strip().lower() for o in args.offer}
    found: set[str] = set()
    for store in await stores.stores_of(db, user, active_only=True):
        title = f"Магазин «{names.get(store.id) or store.store_name or store.id}»"
        products = {p.ozon_product_id: p for p in (await db.execute(select(Product).where(
            Product.user_id == store.id, func.lower(Product.offer_id).in_(wanted)))).scalars()}
        if not products:
            continue
        found |= {p.offer_id.lower() for p in products.values()}
        if not await has_active(db, store.id):
            out(f"{title}: нет действующего ключа Ozon — пропущен.")
            continue
        out(title)
        rows: dict[int, list[tuple[dict, bool, dict]]] = {pid: [] for pid in products}
        try:
            async with await get_ozon_client(store.id, db) as client:
                prices = await products_sync.fetch_prices(client, list(products))
                for a in await promotions_sync.fetch_actions(client):
                    action_id = to_id(a.get("id"))
                    if not action_id:
                        continue
                    for path, inside in ((promotions_sync.PRODUCTS_PATH, True), (promotions_sync.CANDIDATES_PATH, False)):
                        for item in await promotions_sync.fetch_action_products(client, path, action_id):
                            pid = to_id(item.get("id") or item.get("product_id"))
                            if pid in rows:
                                rows[pid].append((a, inside, item))
        except OzonAPIError as exc:
            out(f"  Ozon не ответил: {exc.message}")
            continue
        for pid, p in products.items():
            price = (prices.get(pid) or {}).get("price") or {}
            now = money(price.get("price"))
            out("")
            out(f"  {p.offer_id}: цена товара в Ozon {now if now is not None else '—'}")
            out(f"    цены как есть: {json.dumps(price, ensure_ascii=False)}")
            common: list = []
            for a, inside, item in rows[pid]:
                shared = is_common_price(a.get("title"), a.get("action_type"))
                limit, inner = money(item.get("max_action_price")), money(item.get("action_price"))
                if shared:
                    common.append((a, inside, limit, inner))
                out(f"    «{a.get('title')}» — action_type {a.get('action_type') or '—'}, "
                    f"{'участвует' if inside else 'может участвовать'}, "
                    f"{'считаем с общей ценой' if shared else 'считаем со своей ценой'}")
                out(f"      товар как есть: {json.dumps(item, ensure_ascii=False)}")
            inner_prices = sorted({x for _, inside, _, x in common if inside and x})
            out(f"    Итог: акций с общей ценой {len(common)}, участвует в {sum(1 for c in common if c[1])}; цены в них: "
                + (", ".join(str(x) for x in inner_prices) or "—"))
            if len(inner_prices) == 1:
                out("      цена в них одна" + (" и равна цене товара" if inner_prices[0] == now
                                               else f", но цена товара другая ({now})"))
            elif inner_prices:
                out("      цены в них разные — общей цены по этим данным нет")
            for a, inside, limit, _ in common:
                if now is None or not limit:
                    continue
                if inside != (now <= limit):
                    out(f"      расходится с правилом Ozon: «{a.get('title')}» — порог {limit}, цена {now}, а товар "
                        + ("участвует" if inside else "не участвует"))
    if missing := wanted - found:
        out(f"Нет в каталоге: {', '.join(sorted(missing))}")


COMMANDS = {
    "create-user": create_user, "reset-password": reset_password, "invite": invite, "invites": invites,
    "revoke-invite": revoke_invite, "users": users, "deactivate": deactivate, "activate": activate, "unblock": unblock,
    "resync": resync, "supply-recs-check": supply_recs_check, "telegram-check": telegram_check,
    "price-check": price_check, "cost-floor-check": cost_floor_check,
    "limit-price-check": limit_price_check,
}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="./scripts/admin.sh", description="Команды администратора Ozon Analytics",
                                epilog="Справка по команде: ./scripts/admin.sh <команда> --help")
    p._optionals.title = "параметры"
    sub = p.add_subparsers(dest="command", required=True, metavar="команда", title="команды")
    c = sub.add_parser("create-user", help="создать пользователя")
    c.add_argument("email")
    c.add_argument("--name", help="имя")
    c.add_argument("--ask", action="store_true", help="ввести пароль вручную вместо случайного")
    c = sub.add_parser("reset-password", help="задать новый пароль, завершить все сессии")
    c.add_argument("email")
    c.add_argument("--ask", action="store_true", help="ввести пароль вручную вместо случайного")
    c = sub.add_parser("invite", help="приглашение на регистрацию")
    c.add_argument("--email", help="только для этого адреса")
    c.add_argument("--note", help="для кого (видно только в списке invites)")
    c.add_argument("--days", type=int, help=f"сколько дней действует (по умолчанию {settings.INVITE_DAYS})")
    c = sub.add_parser("invites", help="список приглашений")
    c.add_argument("--all", action="store_true", help="все, а не только действующие")
    c = sub.add_parser("revoke-invite", help="отозвать приглашение")
    c.add_argument("target", help="id из списка invites (первые 8 знаков) или код")
    sub.add_parser("users", help="список пользователей")
    for name, text in (("deactivate", "закрыть доступ"), ("activate", "вернуть доступ"),
                       ("unblock", "снять блокировку входа"),
                       ("resync", "загрузить данные всех магазинов аккаунта из Ozon заново (90 дней)")):
        sub.add_parser(name, help=text).add_argument("email")
    c = sub.add_parser("supply-recs-check", help="что Ozon отвечает на рекомендации поставок (FBO и все схемы)")
    c.add_argument("email")
    c.add_argument("--limit", type=int, default=100, help="сколько товаров спросить (по умолчанию 100)")
    c.add_argument("--offer", action="append", help="артикул товара (можно несколько раз) — спросить только эти")
    c = sub.add_parser("price-check", help="из чего сложился расчёт цены товара (только чтение)")
    c.add_argument("email")
    c.add_argument("offer", help="артикул товара")
    c = sub.add_parser("cost-floor-check", help="какие цены ниже защиты «себестоимость с НДС × 2» (только чтение)")
    c.add_argument("email")
    c = sub.add_parser("limit-price-check", help="цена товара и цены в акциях, как их отдаёт Ozon (только чтение)")
    c.add_argument("email")
    c.add_argument("--offer", action="append", required=True, help="артикул товара (можно несколько раз)")
    c = sub.add_parser("telegram-check", help="почему не приходят уведомления в Telegram (только чтение)")
    c.add_argument("email", nargs="?", help="только этот аккаунт (иначе — все подключённые)")
    c.add_argument("--send", action="store_true", help="отправить тестовое сообщение в подключённый чат")
    for c in sub.choices.values():
        c._positionals.title, c._optionals.title = "аргументы", "параметры"
    return p


async def run(argv: list[str], sessions: async_sessionmaker[AsyncSession], out=print, ask=getpass.getpass) -> int:
    args = parser().parse_args(argv)
    async with sessions() as db:
        try:
            await COMMANDS[args.command](db, args, out, ask)
        except AdminError as e:
            out(f"Ошибка: {e}")
            return 1
    return 0


async def _main(argv: list[str]) -> int:
    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    try:
        return await run(argv, async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


def main() -> int:
    return asyncio.run(_main(sys.argv[1:]))


if __name__ == "__main__":
    sys.exit(main())

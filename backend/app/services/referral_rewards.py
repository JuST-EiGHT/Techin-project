"""Реферальная программа, шаг 11.9: награды промокодами (решение владельца 27.11.2026 — промокоды создаёт сервис в Ozon и
хранит у себя; скидка — только без минуса по рентабельности).

Акция «Скидка по промокоду» создаётся в Ozon по правилу 6: предпросмотр (что уйдёт в Ozon, какие товары прошли проверку
прибыли, какие нет и почему) → подтверждение → запрос без повторов → журнал действий. Методы Ozon — бета
(`/v1/seller-actions/create/voucher`, `/products/add`, `/voucher/get`); описание полей неполное — тело запроса по примерам
документации, ответ и ошибка Ozon — как есть в журнале и у акции. Коды — из файла Ozon, хранятся у нас; код выдаётся
одному участнику (одна запись)."""
import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import referral as eng
from app.engine import referral_rewards as rw
from app.integrations.ozon.errors import (
    OzonAPIError,
    OzonAuthError,
    OzonNotConfiguredError,
    OzonTimeoutError,
)
from app.integrations.ozon.factory import get_ozon_client
from app.models import audit as audit_model
from app.models.product import Product
from app.models.referral import (
    ReferralAction,
    ReferralCode,
    ReferralEvent,
    ReferralParticipant,
    ReferralProgram,
    ReferralReward,
)
from app.services import audit, discounts
from app.services.ozon_reports import _download, _safe_url
from app.services.sync.finance import today_msk
from app.services.sync.products import latest_prices
from app.services.user_settings import get_settings, min_profit

PREVIEW, APPLIED, FAILED, UNKNOWN = "preview", "applied", "failed", "unknown"
PREVIEW_TTL = timedelta(minutes=15)
ENTITY = "referral_action"
CREATE_PATH = "/v1/seller-actions/create/voucher"
ADD_PATH = "/v1/seller-actions/products/add"
CODES_PATH = "/v1/seller-actions/voucher/get"
OZON_BATCH = 100  # товаров в одном запросе /products/add
STATUS_TITLES = {PREVIEW: "Предпросмотр", APPLIED: "Создана в Ozon", FAILED: "Не создана",
                 UNKNOWN: "Ozon не ответил — могла создаться"}


class RewardError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class NotFound(Exception):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def _utc(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


# ---------- правило награды ----------


def rule_of(row: ReferralProgram | None) -> rw.Rule:
    if row is None or row.reward_every is None:
        return rw.Rule()
    return rw.Rule(row.reward_every, row.reward_type or rw.DEFAULT_TYPE,
                   Decimal(row.reward_value) if row.reward_value is not None else rw.DEFAULT_VALUE)


async def on_sale(db: AsyncSession, store_id: uuid.UUID) -> list[Product]:
    return [p for p in (await db.scalars(select(Product).where(
        Product.user_id == store_id, Product.is_archived.is_(False)))).all() if p.ozon_product_id]


async def percent_for(db: AsyncSession, store_id: uuid.UUID, amount: Decimal) -> rw.RubPercent:
    """Желаемая скидка в ₽ → процент по ценам товаров в продаже."""
    snaps = await latest_prices(db, [p.id for p in await on_sale(db, store_id)])
    try:
        return rw.percent_for(amount, [Decimal(s.price) for s in snaps.values() if s.price])
    except rw.RewardError as exc:
        raise RewardError(str(exc)) from exc


async def effective_rule(db: AsyncSession, row: ReferralProgram | None) -> tuple[rw.Rule, rw.RubPercent | None]:
    """Действующее правило — всегда в процентах, если его можно посчитать. Сохранённое раньше в рублях не переписываем:
    процент подбирается по ценам, пока продавец не сохранит правило заново."""
    rule = rule_of(row)
    if row is None or rule.type == rw.PERCENT:
        return rule, None
    try:
        r = await percent_for(db, row.user_id, rule.value)
    except RewardError:
        return rule, None  # цен нет — показываем как сохранено
    return rw.Rule(rule.every, rw.PERCENT, r.percent), r


async def save_rule(db: AsyncSession, store_id: uuid.UUID, every: int, type_: str, value: Decimal) -> rw.Rule:
    """Рубли — сразу в процент: в сообщении другу обещаем ровно то, что будет в промокоде."""
    if type_ == rw.CURRENCY:
        type_, value = rw.PERCENT, (await percent_for(db, store_id, value)).percent
    rule = rw.check_rule(every, type_, value)
    row = await db.get(ReferralProgram, store_id)
    if row is None:
        p = eng.Program()
        row = ReferralProgram(user_id=store_id, campaign_name=p.campaign_name, utm_source=p.utm_source,
                              utm_medium=p.utm_medium)
        db.add(row)
    row.reward_every, row.reward_type, row.reward_value = rule.every, rule.type, rule.value
    await db.commit()
    return rule


# ---------- предпросмотр акции ----------


async def preview(db: AsyncSession, store_id: uuid.UUID, *, discount_type: str, discount_value: Decimal,
                  date_start: date | None, date_end: date | None, count_codes: int, budget: int | None,
                  title: str | None) -> ReferralAction:
    """Какие товары войдут в акцию: каждый — калькулятором цены 4.2 при цене со скидкой, прибыль не ниже минимальной."""
    if discount_type == rw.CURRENCY:
        discount_value = (await percent_for(db, store_id, discount_value)).percent
    today = today_msk()
    d0, d1 = rw.default_dates(today)
    start, end = date_start or d0, date_end or d1
    try:
        rw.check_action(discount_value, start, end, count_codes, today)
    except rw.RewardError as exc:
        raise RewardError(str(exc)) from exc
    products = await on_sale(db, store_id)
    if not products:
        raise RewardError("В каталоге нет товаров в продаже — обновите товары из Ozon")
    ctx = await discounts.load_context(db, store_id, {p.id for p in products})
    floor = min_profit(await get_settings(db, store_id))
    ok, blocked = [], []
    for p in sorted(products, key=lambda x: x.offer_id):
        base = discounts.calculate(ctx, p, None)
        price = base.price
        new_price = rw.discounted(price, discount_value) if price else None
        c = discounts.calculate(ctx, p, new_price) if new_price else base
        check = rw.check_product(price, c.unit_profit, c.missing, floor)
        item = {"product_id": str(p.id), "ozon_product_id": p.ozon_product_id, "offer_id": p.offer_id, "name": p.name,
                "price": str(price) if price else None, "discounted": str(new_price) if new_price else None,
                "unit_profit": str(c.unit_profit) if c.unit_profit is not None else None,
                "max_percent": str(v) if (v := rw.max_safe_percent(price, base.breakeven) if price else None) is not None
                else None}
        if check.ok:
            ok.append(item)
        else:
            blocked.append({**item, "reason": check.reason})
    if not ok:
        raise RewardError("Ни один товар не проходит: с такой скидкой прибыль уходит в минус или её не посчитать. "
                          "Уменьшите скидку — у товаров в предпросмотре видно, до скольки процентов можно")
    prices = [Decimal(x["price"]) for x in ok]
    a = ReferralAction(
        user_id=store_id, status=PREVIEW, title=(title or "").strip()[:256] or f"Промокоды за друзей {today:%d.%m.%Y}",
        discount_type=rw.PERCENT, discount_value=discount_value, date_start=start, date_end=end,
        count_codes=count_codes, budget=budget or rw.default_budget(discount_value, prices, count_codes),
        products=ok, blocked=blocked or None, created_at=_now(),
    )
    db.add(a)
    await db.commit()
    return a


def create_body(a: ReferralAction) -> dict:
    """Тело `/v1/seller-actions/create/voucher` — по примеру документации Ozon; коды приватные, `count_codes` штук."""
    def at(d: date, end: bool) -> str:  # дни акции — по Москве, весь день окончания включительно
        return f"{d.isoformat()}T{'23:59:59' if end else '00:00:00'}+03:00"
    return {
        "title": a.title, "discount_type": rw.OZON_PERCENT, "discount_value": float(a.discount_value),
        "date_start": at(a.date_start, False), "date_end": at(a.date_end, True), "budget": int(a.budget),
        "voucher_parameters": {"count_codes": a.count_codes, "is_private": True, "type": "ONE"},
    }


def products_body(action_id: int, a: ReferralAction, items: list[dict]) -> dict:
    return {"action_id": action_id, "products": [
        {"product_id": int(x["ozon_product_id"]), "discount_percent": float(a.discount_value)} for x in items]}


# ---------- создание в Ozon ----------


def _failure(exc: OzonAPIError) -> tuple[str, str]:
    if isinstance(exc, OzonNotConfiguredError):
        return FAILED, exc.message
    if isinstance(exc, OzonAuthError):
        return FAILED, f"{exc.message}. Проверьте, что у API-ключа есть права на акции."
    if isinstance(exc, OzonTimeoutError):
        return UNKNOWN, "Ozon не ответил вовремя — акция могла создаться. Проверьте в кабинете Ozon: Акции → Мои акции."
    detail = f": {exc.ozon_message}" if exc.ozon_message and exc.status_code and exc.status_code < 500 else ""
    return FAILED, f"{exc.message}{detail}"


def _audit(db, store_id, a: ReferralAction, status: str, request, *, req=None, resp=None, error=None) -> None:
    audit.record(db, store_id, action="referral_voucher_create", entity_type=ENTITY, entity_id=str(a.id), status=status,
                 after={"title": a.title, "discount_type": a.discount_type, "discount_value": str(a.discount_value),
                        "date_start": a.date_start.isoformat(), "date_end": a.date_end.isoformat(),
                        "count_codes": a.count_codes, "budget": a.budget, "products": len(a.products),
                        "ozon_action_id": a.ozon_action_id},
                 ozon_request=req, ozon_response=resp, error=error, request=request)


async def apply(db: AsyncSession, store_id: uuid.UUID, preview_id: uuid.UUID, *, confirmed: bool,
                request: Request | None = None) -> ReferralAction:
    """Создать акцию в Ozon по предпросмотру: один раз, без повторов; итог — новая запись со ссылкой на предпросмотр."""
    p = await db.get(ReferralAction, preview_id)
    if p is None or p.user_id != store_id or p.status != PREVIEW:
        raise RewardError("Предпросмотр не найден — рассчитайте заново", 404)
    if _utc(p.created_at) + PREVIEW_TTL < _now():
        raise RewardError("Предпросмотр устарел — рассчитайте заново: цены и себестоимость могли измениться", 410)
    if p.discount_type != rw.PERCENT:  # рассчитан до обновления сервиса
        raise RewardError("Ozon больше не принимает скидку в рублях — рассчитайте заново: сервис подберёт процент", 410)
    if not confirmed:
        raise RewardError("Подтвердите: акция создаётся в кабинете Ozon, скидку по промокодам оплачиваете вы")
    a = ReferralAction(
        user_id=store_id, status=UNKNOWN, preview_id=p.id, title=p.title, discount_type=p.discount_type,
        discount_value=p.discount_value, date_start=p.date_start, date_end=p.date_end, count_codes=p.count_codes,
        budget=p.budget, products=p.products, blocked=p.blocked, created_at=_now(), ozon_requests=[],
    )
    db.add(a)
    try:
        await db.commit()  # попытка — до запроса в Ozon: упадём посреди запроса — история скажет «могла создаться»
    except IntegrityError:
        await db.rollback()
        raise RewardError("Эта акция уже отправлена в Ozon. Чтобы создать ещё одну, сделайте новый предпросмотр", 409) from None
    log: list[dict] = []
    try:
        client = await get_ozon_client(store_id, db, retry=False)
    except OzonAPIError as exc:
        a.status, a.error = _failure(exc)
        _audit(db, store_id, a, a.status, request, error=a.error)
        await db.commit()
        return a
    async with client:
        body = create_body(a)
        try:
            resp = await client.request("POST", CREATE_PATH, body)
        except OzonAPIError as exc:
            a.status, a.error = _failure(exc)
            log.append({"path": CREATE_PATH, "body": body, "error": a.error})
            a.ozon_requests = log
            _audit(db, store_id, a, a.status, request, req={"path": CREATE_PATH, "body": body}, error=a.error,
                   resp={"status_code": exc.status_code, "message": exc.ozon_message})
            await db.commit()
            return a
        resp = resp if isinstance(resp, dict) else {}
        log.append({"path": CREATE_PATH, "body": body, "response": resp})
        action_id = resp.get("action_id") or (resp.get("result") or {}).get("action_id")
        if not action_id:
            a.status, a.error = FAILED, "Ozon не вернул номер акции — проверьте в кабинете Ozon: Акции → Мои акции"
            a.ozon_requests = log
            _audit(db, store_id, a, audit_model.FAILED, request, req={"path": CREATE_PATH, "body": body}, resp=resp,
                   error=a.error)
            await db.commit()
            return a
        a.ozon_action_id, a.status = int(action_id), APPLIED
        errors = []
        for i in range(0, len(a.products), OZON_BATCH):
            pb = products_body(a.ozon_action_id, a, a.products[i:i + OZON_BATCH])
            try:
                presp = await client.request("POST", ADD_PATH, pb)
                log.append({"path": ADD_PATH, "body": pb, "response": presp if isinstance(presp, dict) else {}})
            except OzonAPIError as exc:
                _, text = _failure(exc)
                errors.append(text)
                log.append({"path": ADD_PATH, "body": pb, "error": text})
        if errors:
            a.error = ("Акция создана, но товары добавились не все: " + "; ".join(errors) +
                       ". Добавьте их в кабинете Ozon: Акции → Мои акции.")
        a.ozon_requests = log
        _audit(db, store_id, a, audit_model.APPLIED, request, req={"path": CREATE_PATH, "body": body}, resp=resp,
               error=a.error)
        await db.commit()
        try:
            await load_codes(db, store_id, a.id, client=client)
        except RewardError:
            pass  # коды Ozon может готовить не сразу — «Загрузить коды» позже
    return a


# ---------- коды ----------


def parse_codes(content: bytes) -> list[str]:
    """Коды из CSV Ozon: колонка с «код» / «code» в заголовке, иначе первая; пустые и повторы — пропускаем."""
    text = content.decode("utf-8-sig", errors="replace")
    sample = text[:2000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return []
    head = [c.strip().lower() for c in rows[0]]
    col = next((i for i, h in enumerate(head) if "код" in h or "code" in h), None)
    body = rows[1:] if col is not None else rows
    col = col or 0
    out: list[str] = []
    for r in body:
        if col < len(r) and (c := r[col].strip()) and c not in out and len(c) <= 64:
            out.append(c)
    return out


async def load_codes(db: AsyncSession, store_id: uuid.UUID, action_id: uuid.UUID, client=None) -> int:
    """Скачать файл промокодов акции из Ozon и сохранить новые коды. Возвращает, сколько добавлено."""
    a = await db.get(ReferralAction, action_id)
    if a is None or a.user_id != store_id:
        raise NotFound
    if a.status != APPLIED or not a.ozon_action_id:
        raise RewardError("Коды есть только у акции, созданной в Ozon")
    own = client is None
    try:
        if own:
            client = await get_ozon_client(store_id, db)
            await client.__aenter__()
        resp = await client.request("POST", CODES_PATH, {"action_id": a.ozon_action_id})
    except OzonAPIError as exc:
        raise RewardError(_failure(exc)[1]) from exc
    finally:
        if own and client is not None:
            await client.__aexit__(None, None, None)
    url = (resp or {}).get("file") if isinstance(resp, dict) else None
    if not url:
        raise RewardError("Ozon ещё не подготовил промокоды — попробуйте через несколько минут")
    if not _safe_url(url):
        raise RewardError("Ozon прислал ссылку на файл не со своего адреса — скачайте коды в кабинете Ozon")
    try:
        codes = parse_codes(await _download(url))
    except Exception as exc:
        raise RewardError("Не удалось скачать файл промокодов — попробуйте ещё раз") from exc
    have = set((await db.scalars(select(ReferralCode.code).where(ReferralCode.action_id == a.id))).all())
    new = [c for c in codes if c not in have]
    for c in new:
        db.add(ReferralCode(user_id=store_id, action_id=a.id, code=c, loaded_at=_now()))
    a.codes_loaded_at = _now()
    await db.commit()
    return len(new)


async def actions(db: AsyncSession, store_id: uuid.UUID) -> list[dict]:
    """Попытки создать акцию (без предпросмотров) с кодами: всего, выдано, свободно."""
    rows = (await db.scalars(select(ReferralAction).where(
        ReferralAction.user_id == store_id, ReferralAction.status != PREVIEW).order_by(
        ReferralAction.created_at.desc()))).all()
    if not rows:
        return []
    ids = [r.id for r in rows]
    total = dict((await db.execute(select(ReferralCode.action_id, func.count()).where(
        ReferralCode.action_id.in_(ids)).group_by(ReferralCode.action_id))).all())
    issued = dict((await db.execute(select(ReferralCode.action_id, func.count()).join(
        ReferralReward, ReferralReward.code_id == ReferralCode.id).where(
        ReferralCode.action_id.in_(ids)).group_by(ReferralCode.action_id))).all())
    today = today_msk()
    return [{
        "id": r.id, "status": r.status, "status_title": STATUS_TITLES[r.status], "ozon_action_id": r.ozon_action_id,
        "title": r.title, "discount_type": r.discount_type, "discount_value": r.discount_value,
        "date_start": r.date_start, "date_end": r.date_end, "active": r.status == APPLIED and r.date_end >= today,
        "count_codes": r.count_codes, "budget": r.budget, "products": len(r.products),
        "blocked": len(r.blocked or []), "error": r.error, "created_at": _utc(r.created_at),
        "codes_loaded_at": _utc(r.codes_loaded_at), "codes": total.get(r.id, 0), "issued": issued.get(r.id, 0),
        "free": total.get(r.id, 0) - issued.get(r.id, 0),
    } for r in rows]


# ---------- выдача ----------


def discount_text(type_: str, value: Decimal) -> str:
    """«10 %», «150 ₽», «99,50 ₽» — без лишних нулей, запятая вместо точки."""
    v = Decimal(value).normalize()
    text = f"{v:f}".replace(".", ",")
    return f"{text} %" if type_ == rw.PERCENT else f"{text} ₽"


async def issued_by_participant(db: AsyncSession, store_id: uuid.UUID) -> dict[uuid.UUID, list[dict]]:
    out: dict[uuid.UUID, list[dict]] = {}
    sent = {e.reward_id: e for e in (await db.scalars(select(ReferralEvent).where(
        ReferralEvent.user_id == store_id, ReferralEvent.kind == "reward_sent"))).all()}
    for rew, code, act in (await db.execute(
            select(ReferralReward, ReferralCode, ReferralAction)
            .join(ReferralCode, ReferralCode.id == ReferralReward.code_id)
            .join(ReferralAction, ReferralAction.id == ReferralCode.action_id)
            .where(ReferralReward.user_id == store_id).order_by(ReferralReward.issued_at))).all():
        ev = sent.get(rew.id)
        out.setdefault(rew.participant_id, []).append({
            "id": rew.id, "code": code.code, "issued_at": _utc(rew.issued_at), "valid_until": act.date_end,
            "discount": discount_text(act.discount_type, act.discount_value),
            "sent_on": ev.sent_on if ev else None, "sent_channel": eng.SENT_CHANNELS.get(ev.channel) if ev and ev.channel
            else None,
        })
    return out


async def issue(db: AsyncSession, store_id: uuid.UUID, participant_id: uuid.UUID, earned: int) -> dict:
    """Выдать участнику следующий свободный код действующей акции (самой ранней). Положено — по правилу и выкупленным
    покупкам друзей (11.8): выдано не больше, чем положено."""
    p = await db.get(ReferralParticipant, participant_id)
    if p is None or p.user_id != store_id:
        raise NotFound
    if p.deleted_at is not None:
        raise RewardError("Участник убран из программы — сначала верните его")
    have = await db.scalar(select(func.count()).select_from(ReferralReward).where(
        ReferralReward.user_id == store_id, ReferralReward.participant_id == p.id)) or 0
    if earned <= have:
        raise RewardError("Награда пока не положена: выдано столько, сколько заработано выкупленными покупками друзей")
    today = today_msk()
    code = await db.scalar(
        select(ReferralCode).join(ReferralAction, ReferralAction.id == ReferralCode.action_id)
        .outerjoin(ReferralReward, ReferralReward.code_id == ReferralCode.id)
        .where(ReferralCode.user_id == store_id, ReferralAction.status == APPLIED, ReferralAction.date_end >= today,
               ReferralReward.id.is_(None))
        .order_by(ReferralAction.date_end, ReferralCode.loaded_at, ReferralCode.code).limit(1))
    if code is None:
        raise RewardError("Свободных промокодов нет — создайте акцию с промокодами или загрузите коды из Ozon")
    rew = ReferralReward(user_id=store_id, participant_id=p.id, code_id=code.id, issued_at=_now())
    db.add(rew)
    await db.flush()
    db.add(ReferralEvent(user_id=store_id, participant_id=p.id, kind="reward_issued", reward_id=rew.id,
                         note=f"Промокод {code.code}", created_at=_now()))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise RewardError("Этот код только что выдан другому участнику — нажмите ещё раз", 409) from None
    return (await issued_by_participant(db, store_id))[p.id][-1]


async def mark_reward_sent(db: AsyncSession, store_id: uuid.UUID, reward_id: uuid.UUID, channel: str,
                           sent_on: date | None, note: str | None) -> None:
    rew = await db.get(ReferralReward, reward_id)
    if rew is None or rew.user_id != store_id:
        raise NotFound
    day = sent_on or today_msk()
    if day > today_msk():
        raise RewardError("Дата отправки — не позже сегодняшней")
    db.add(ReferralEvent(user_id=store_id, participant_id=rew.participant_id, kind="reward_sent", reward_id=rew.id,
                         channel=channel, sent_on=day, note=(note or "").strip() or None, created_at=_now()))
    await db.commit()

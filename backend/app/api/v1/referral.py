"""«Продвижение → Реферальная программа». 11.8 — покупки друзей по отчётам Ozon «Внешний трафик» (GET /purchases),
11.9 — награды промокодами: правило, акция «Скидка по промокоду» в Ozon (предпросмотр → подтверждение → журнал), коды,
выдача участнику. 11.10 — тексты сообщений (PUT /messages) и напоминания (PUT /reminders); после действий напоминания
обновляются сразу. Шаг 11.7: тем, кто оставил отзыв, — личная ссылка с UTM-метками и кодом
участника; продавец отправляет её сам и отмечает «Отправлено». Покупки друзей — 11.8, награды промокодами — 11.9."""
import uuid
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.files import attachment
from app.db.session import get_db
from app.engine import referral as eng
from app.engine import referral_messages as msg
from app.engine import traffic_links as tl
from app.models.user import User
from app.schemas.referral import (
    ActionPreview,
    ActionPreviewIn,
    ActionProduct,
    ActionRow,
    ApplyIn,
    IssuedCode,
    MessagesUpdate,
    Participant,
    ParticipantCreate,
    ParticipantEvent,
    ParticipantList,
    ParticipantUpdate,
    ProgramUpdate,
    Purchase,
    PurchaseList,
    ReferralSettings,
    RemindersUpdate,
    RewardRule,
    RewardSentIn,
    RubPercentOut,
    RuleUpdate,
    SentIn,
)
from app.services import audit, referral_orders, referral_rewards
from app.services import referral as svc
from app.services.stores import get_current_store
from app.services.sync.finance import today_msk

router = APIRouter(prefix="/referral", tags=["referral"])

Tab = Literal["all", "new", "sent", "bought", "reward", "deleted"]
ERRORS = (eng.ReferralError, tl.LinkError)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def _gone() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Участник не найден")


@router.get("/settings", response_model=ReferralSettings)
async def get_settings(user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Метки личных ссылок программы, ссылка на магазин, префикс магазина, где можно отправить ссылку."""
    return await svc.settings(db, user.id)


@router.put("/settings", response_model=ReferralSettings)
async def put_settings(data: ProgramUpdate, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Новые метки — только для новых участников: уже отправленные ссылки не меняются."""
    try:
        return await svc.save_settings(db, user.id, data)
    except ERRORS as exc:
        raise _bad(exc) from exc


@router.put("/messages", response_model=ReferralSettings)
async def put_messages(data: MessagesUpdate, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Тексты сообщений участнику — приглашение с личной ссылкой и награда с промокодом (шаг 11.10). Пустой текст —
    снова текст по умолчанию; уже отправленные сообщения не меняются."""
    try:
        return await svc.save_messages(db, user.id, data)
    except msg.MessageError as exc:
        raise _bad(exc) from exc


@router.put("/reminders", response_model=ReferralSettings)
async def put_reminders(data: RemindersUpdate, user: User = Depends(get_current_store),
                        db: AsyncSession = Depends(get_db)):
    """Когда напоминать: отчёт «по заказам» старше N дней, свободных промокодов меньше N (0 — не напоминать)."""
    try:
        res = await svc.save_reminders(db, user.id, data)
    except msg.MessageError as exc:
        raise _bad(exc) from exc
    await svc.refresh_alerts(db, user.id)
    return res


async def _list(db, user, tab, search, date_from, date_to, channel, product_id) -> ParticipantList:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Период: дата начала позже даты окончания")
    return await svc.list_participants(db, user.id, tab=tab, search=search, date_from=date_from, date_to=date_to,
                                       channel=channel, product_id=product_id)


@router.get("/participants", response_model=ParticipantList)
async def list_participants(
    tab: Tab = Query("all", description="all · new — ссылка не отправлена · sent — отправлена · bought — друзья купили · "
                     "reward — ждут награды · deleted — убраны"),
    search: str | None = Query(None, max_length=200, description="Имя, код, артикул, название, заметка"),
    date_from: date | None = Query(None, description="Добавлен с"),
    date_to: date | None = Query(None),
    channel: str | None = Query(None, max_length=16, description="Где отправлена ссылка"),
    product_id: uuid.UUID | None = Query(None),
    user: User = Depends(get_current_store),
    db: AsyncSession = Depends(get_db),
):
    return await _list(db, user, tab, search, date_from, date_to, channel, product_id)


@router.get("/participants/export", response_class=Response)
async def export_participants(
    tab: Tab = Query("all"),
    search: str | None = Query(None, max_length=200),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    channel: str | None = Query(None, max_length=16),
    product_id: uuid.UUID | None = Query(None),
    user: User = Depends(get_current_store),
    db: AsyncSession = Depends(get_db),
):
    """Участники в Excel — те же, что на странице."""
    res = await _list(db, user, tab, search, date_from, date_to, channel, product_id)
    return attachment(svc.to_xlsx(res.items), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                      f"Реферальная программа {today_msk():%d.%m.%Y}.xlsx", "referral.xlsx")


@router.post("/participants", response_model=Participant, status_code=status.HTTP_201_CREATED)
async def create_participant(data: ParticipantCreate, user: User = Depends(get_current_store),
                             db: AsyncSession = Depends(get_db)):
    """Добавить участника — сразу создаётся его личная ссылка (видна и в «Созданных ссылках»)."""
    try:
        return await svc.create(db, user.id, data)
    except ERRORS as exc:
        raise _bad(exc) from exc


@router.patch("/participants/{participant_id}", response_model=Participant)
async def update_participant(participant_id: uuid.UUID, data: ParticipantUpdate,
                             user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    try:
        return await svc.update(db, user.id, participant_id, data)
    except svc.NotFound as exc:
        raise _gone() from exc
    except ERRORS as exc:
        raise _bad(exc) from exc


@router.post("/participants/{participant_id}/sent", response_model=Participant)
async def mark_sent(participant_id: uuid.UUID, data: SentIn, user: User = Depends(get_current_store),
                    db: AsyncSession = Depends(get_db)):
    """Отметить, что ссылку отправили: где и когда."""
    try:
        res = await svc.mark_sent(db, user.id, participant_id, data)
    except svc.NotFound as exc:
        raise _gone() from exc
    except ERRORS as exc:
        raise _bad(exc) from exc
    await svc.refresh_alerts(db, user.id)
    return res


@router.post("/participants/{participant_id}/unsent", response_model=Participant)
async def unmark_sent(participant_id: uuid.UUID, user: User = Depends(get_current_store),
                      db: AsyncSession = Depends(get_db)):
    try:
        res = await svc.unmark_sent(db, user.id, participant_id)
    except svc.NotFound as exc:
        raise _gone() from exc
    await svc.refresh_alerts(db, user.id)
    return res


@router.delete("/participants/{participant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_participant(participant_id: uuid.UUID, user: User = Depends(get_current_store),
                             db: AsyncSession = Depends(get_db)):
    try:
        await svc.delete(db, user.id, participant_id)
    except svc.NotFound as exc:
        raise _gone() from exc
    await svc.refresh_alerts(db, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/participants/{participant_id}/restore", response_model=Participant)
async def restore_participant(participant_id: uuid.UUID, user: User = Depends(get_current_store),
                              db: AsyncSession = Depends(get_db)):
    try:
        res = await svc.restore(db, user.id, participant_id)
    except svc.NotFound as exc:
        raise _gone() from exc
    await svc.refresh_alerts(db, user.id)
    return res


@router.get("/participants/{participant_id}/events", response_model=list[ParticipantEvent])
async def participant_events(participant_id: uuid.UUID, user: User = Depends(get_current_store),
                             db: AsyncSession = Depends(get_db)):
    try:
        return await svc.events(db, user.id, participant_id)
    except svc.NotFound as exc:
        raise _gone() from exc


# ---------- 11.8: покупки друзей ----------


@router.get("/purchases", response_model=PurchaseList)
async def purchases(
    participant_id: uuid.UUID | None = Query(None),
    status_filter: str | None = Query(None, alias="status", max_length=16,
                                      description="bought · returned · cancelled · waiting · not_found · ambiguous · no_number"),
    user: User = Depends(get_current_store),
    db: AsyncSession = Depends(get_db),
):
    """Заказы друзей участников из отчётов Ozon «по заказам» и что с ними стало: засчитано — только выкупленное."""
    stats = await referral_orders.purchases(db, user.id)
    parts = await svc.participants_by_id(db, user.id)
    skus = {x.row.sku for s in stats.values() for x in s.purchases if x.row.sku}
    by_sku = await svc.products_by_sku(db, user.id, skus)
    items: list[Purchase] = []
    for pid, s in stats.items():
        if participant_id and pid != participant_id:
            continue
        p = parts.get(pid)
        for x in s.purchases:
            items.append(Purchase(
                participant_id=pid, participant_name=p.name if p else "", code=p.code if p else "", day=x.row.day,
                sku=x.row.sku, product_name=x.row.product_name, product_id=by_sku.get(x.row.sku),
                kind=x.row.kind, qty=x.row.qty, amount=x.row.amount, amount_no_promo=x.row.amount_no_promo,
                order_number=x.row.order_number, found_order=x.verdict.order_number, status=x.verdict.status,
                status_title=x.verdict.title, hint=x.verdict.hint,
            ))
    counts: dict[str, int] = {"all": len(items)}
    for i in items:
        counts[i.status] = counts.get(i.status, 0) + 1
    if status_filter:
        items = [i for i in items if i.status == status_filter]
    items.sort(key=lambda i: i.day, reverse=True)
    return PurchaseList(items=items, total=len(items), counts=counts)


# ---------- 11.9: награды промокодами ----------


def _reward_bad(exc: referral_rewards.RewardError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/reward-percent", response_model=RubPercentOut)
async def reward_percent(amount: Decimal = Query(..., gt=0, le=1_000_000, decimal_places=2),
                         user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Какой процент примерно равен скидке в ₽ — по ценам товаров в продаже."""
    try:
        r = await referral_rewards.percent_for(db, user.id, amount)
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    return RubPercentOut(**asdict(r))


@router.put("/reward-rule", response_model=RewardRule)
async def put_rule(data: RuleUpdate, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Промокод — за каждые N выкупленных покупок друзей; скидка в %, рубли пересчитываются в процент."""
    from app.engine.referral_rewards import RewardError as RuleError

    try:
        r = await referral_rewards.save_rule(db, user.id, data.every, data.type, data.value)
    except RuleError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    return RewardRule(every=r.every, type=r.type, value=r.value, defaults=False)


def _preview_out(a) -> ActionPreview:
    from app.services.referral_rewards import PREVIEW_TTL, _utc, create_body

    def prod(x):
        return ActionProduct(product_id=x["product_id"], offer_id=x["offer_id"], name=x.get("name"), price=x.get("price"),
                             discounted=x.get("discounted"), unit_profit=x.get("unit_profit"),
                             max_percent=x.get("max_percent"), reason=x.get("reason"))
    return ActionPreview(
        id=a.id, title=a.title, discount_type=a.discount_type, discount_value=a.discount_value,
        date_start=a.date_start, date_end=a.date_end, count_codes=a.count_codes, budget=a.budget,
        products=[prod(x) for x in a.products], blocked=[prod(x) for x in a.blocked or []],
        ozon_request=create_body(a), expires_at=_utc(a.created_at) + PREVIEW_TTL,
    )


@router.post("/actions/preview", response_model=ActionPreview, dependencies=[Depends(audit.read_only)])
async def action_preview(data: ActionPreviewIn, user: User = Depends(get_current_store),
                         db: AsyncSession = Depends(get_db)):
    """Какие товары войдут в акцию с промокодами: с этой скидкой прибыль с продажи — не ниже минимальной."""
    try:
        a = await referral_rewards.preview(
            db, user.id, discount_type=data.discount_type, discount_value=data.discount_value,
            date_start=data.date_start, date_end=data.date_end, count_codes=data.count_codes, budget=data.budget,
            title=data.title)
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    return _preview_out(a)


@router.post("/actions/{preview_id}/apply", response_model=ActionRow)
async def action_apply(preview_id: uuid.UUID, data: ApplyIn, request: Request, user: User = Depends(get_current_store),
                       db: AsyncSession = Depends(get_db)):
    """Создать акцию в Ozon по предпросмотру — один раз; что ушло и что ответил Ozon — в журнале действий."""
    try:
        a = await referral_rewards.apply(db, user.id, preview_id, confirmed=data.confirmed, request=request)
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    await svc.refresh_alerts(db, user.id)
    return next(r for r in await referral_rewards.actions(db, user.id) if r["id"] == a.id)


@router.get("/actions", response_model=list[ActionRow])
async def actions(user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    return await referral_rewards.actions(db, user.id)


@router.post("/actions/{action_id}/codes", response_model=ActionRow)
async def load_codes(action_id: uuid.UUID, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Скачать промокоды акции из Ozon (новые добавятся, уже загруженные — без повторов)."""
    try:
        await referral_rewards.load_codes(db, user.id, action_id)
    except referral_rewards.NotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Акция не найдена") from exc
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    await svc.refresh_alerts(db, user.id)
    return next(r for r in await referral_rewards.actions(db, user.id) if r["id"] == action_id)


@router.post("/participants/{participant_id}/reward", response_model=IssuedCode)
async def issue_reward(participant_id: uuid.UUID, user: User = Depends(get_current_store),
                       db: AsyncSession = Depends(get_db)):
    """Выдать участнику промокод — если положен по правилу за выкупленные покупки друзей. В ответе — и готовое
    сообщение с кодом (шаг 11.10)."""
    try:
        p = await svc.get(db, user.id, participant_id)
        code = await referral_rewards.issue(db, user.id, participant_id, p.rewards.earned)
    except (svc.NotFound, referral_rewards.NotFound) as exc:
        raise _gone() from exc
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    await svc.refresh_alerts(db, user.id)
    p = await svc.get(db, user.id, participant_id)
    return next((c for c in p.rewards.codes if c.id == code["id"]), IssuedCode(**code))


@router.post("/rewards/{reward_id}/sent", status_code=status.HTTP_204_NO_CONTENT)
async def reward_sent(reward_id: uuid.UUID, data: RewardSentIn, user: User = Depends(get_current_store),
                      db: AsyncSession = Depends(get_db)):
    try:
        await referral_rewards.mark_reward_sent(db, user.id, reward_id, data.channel, data.sent_on, data.note)
    except referral_rewards.NotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Промокод не найден") from exc
    except referral_rewards.RewardError as exc:
        raise _reward_bad(exc) from exc
    await svc.refresh_alerts(db, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


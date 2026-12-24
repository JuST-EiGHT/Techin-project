"""Лесенка акций (шаг 9.2, docs/PROMO_LADDER.md): «Товары → Акции → Рекомендуемые акции».

Список товаров по вкладкам, план товара (рекомендация или сохранённая версия), расчёт без сохранения, сохранение
версии, закрытие, история; отправка действий — предпросмотр → применение по номеру списка один раз. Настройки
лесенки магазина. Данные — текущего магазина."""
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.sync import QUEUE_UNAVAILABLE, QueueUnavailable, queue_sync
from app.db.session import get_db
from app.engine import promo_ladder as lad
from app.models.promo_ladder import PromoLadderAction
from app.models.user import User
from app.schemas.promo_ladder import (
    ActionItemIn,
    ActionOut,
    ApplyIn,
    ApplyOut,
    CalculateIn,
    CloseIn,
    DoneOut,
    HistoryOut,
    LadderSettings,
    LadderSettingsIn,
    Overview,
    OverviewRow,
    PlanOut,
    PreviewIn,
    PreviewOut,
    ProductRef,
    PromoOut,
    SaveIn,
    SegmentOut,
    Span,
    StepOut,
    TermOut,
    Thresholds,
    TodoOut,
    VersionOut,
)
from app.services import audit, promo_terms
from app.services import promo_ladder as svc
from app.services.stores import get_current_store
from app.services.sync.runner import SyncAlreadyRunning
from app.services.user_settings import get_settings

router = APIRouter(prefix="/promo-ladder", tags=["promo-ladder"])

Tab = Literal["due", "active", "can_start", "stale", "raise", "all"]


def _fail(exc: svc.LadderError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _ref(p) -> ProductRef:
    return ProductRef(id=p.id, offer_id=p.offer_id, name=p.name, ozon_sku=p.ozon_sku)


def _uuid(key: str | None) -> uuid.UUID | None:
    return uuid.UUID(key) if key else None


def _spans(seen: dict[str, list], key: str | None) -> list[Span]:
    return [Span(start=a, end=b) for a, b in seen.get(key or "", [])]


def _todo(t: lad.Todo, now: datetime, seen: dict[str, list] | None = None) -> TodoOut:
    return TodoOut(kind=t.kind, promotion_id=_uuid(t.key), title=t.title, reason=t.reason, price=t.price,
                   current=t.current, old_price=t.old_price, deadline=t.deadline, best_before=t.best_before,
                   due_at=t.due_at, enter_day=t.enter_day, enter_from=t.enter_from, exit_day=t.exit_day,
                   visible=_spans(seen or {}, t.key) if t.kind == lad.JOIN else [], urgent=t.urgent, deep=t.deep,
                   step_no=t.step_no, steps_total=t.steps_total, sendable=t.sendable, ready=t.ready(now), hold=t.hold,
                   locked=t.locked)


def _settings(s: lad.Settings) -> LadderSettings:
    return LadderSettings(**svc.settings_dict(s))


def plan_out(plan: svc.Plan, s: lad.Settings, now: datetime) -> PlanOut:
    data, th = plan.data, plan.th
    order = {c.key: c.order for c in plan.choices}
    keys = {st.promo.key for st in plan.steps}
    today = now.astimezone(lad.MSK).date()
    live = [p.current_price for p in data.promos if p.participating and p.current_price is not None
            and not p.ended(now) and p.active_on(today)]
    econ = data.econ
    seen = lad.visible(plan.days)  # когда цена акции — цена покупателя
    terms = {}  # условия акции с бустингом этого товара (9.2a)
    for k, (promo, row) in data.rows.items():
        items, top = promo_terms.of(promo, now, row)
        terms[k] = ([TermOut(**t.__dict__) for t in items], [TermOut(**t.__dict__) for t in top])
    return PlanOut(
        product=_ref(data.product), price=data.price, old_price=data.old_price, cost=data.cost, on_hand=data.on_hand,
        # правка 17.12: покупатель видит самую низкую из идущих акций, но не выше цены без скидок
        now_price=min([*live, *([data.price] if data.price else [])]) if live else data.price,
        thresholds=Thresholds(breakeven=th.breakeven, floor=th.floor, floor_by=th.floor_by, target=th.target,
                              anchor=th.anchor, raise_target=lad.raise_target(th, s)) if th else None,
        settings=_settings(s), has_ladder=data.version is not None,
        version_no=data.version.no if data.version else None,
        saved_at=data.version.created_at if data.version else None, recommended=plan.recommended,
        stale=plan.stale, problem=plan.problem, common_count=len(data.shared),
        promos=[PromoOut(
            promotion_id=uuid.UUID(p.key), title=p.title, start=p.start, end=p.end, freeze=p.freeze,
            max_price=p.max_price, participating=p.participating, current_price=p.current_price,
            current_margin=econ.margin(p.current_price) if econ and p.current_price else None,
            whole_stock=p.whole_stock, boosting=p.boosting, frozen=p.frozen(now), in_plan=p.key in keys,
            unknown_type=not data.known(p.key),
            highlights=terms.get(p.key, ([], []))[1], terms=terms.get(p.key, ([], []))[0],
        ) for p in data.promos],
        steps=[StepOut(
            promotion_id=uuid.UUID(st.promo.key), title=st.promo.title, start=st.promo.start, end=st.promo.end,
            freeze=st.promo.freeze, max_price=st.promo.max_price, participating=st.promo.participating,
            current_price=st.promo.current_price, whole_stock=st.promo.whole_stock, group=st.group, role=st.role,
            position=st.position, order=order.get(st.promo.key), goal=st.goal, upper=st.upper,
            auto_price=st.auto_price, owner_price=st.owner_price, price=st.price, binding=st.binding,
            status=st.status, margin=st.margin, profit=st.profit, discount_pct=st.discount_pct,
            whole_stock_profit=st.whole_stock_profit, warnings=st.warnings,
            highlights=terms.get(st.promo.key, ([], []))[1], enter_day=st.enter_day, send_from=st.send_from,
            enter_to=st.enter_to, exit_day=st.exit_day, days=st.days, in_ozon_from=st.in_ozon_from,
            visible=_spans(seen, st.promo.key),
        ) for st in plan.steps],
        todo=[_todo(t, now, seen) for t in plan.todo],
        timeline=[SegmentOut(start=g.start, end=g.end, price=g.price, promotions=[uuid.UUID(k) for k in g.keys],
                             lowest=_uuid(g.lowest), below_floor=g.below_floor, anchor_broken=g.anchor_broken,
                             gap=g.gap) for g in lad.segments(plan.days)],
    )


def action_out(r: PromoLadderAction) -> ActionOut:
    return ActionOut(id=r.id, product_id=r.product_id, kind=r.kind, promotion_id=r.promotion_id, title=r.title,
                     price=r.price, old_price=r.old_price, current=r.current, status=r.status,
                     errors=r.errors or [], warnings=r.warnings or [], message=r.message, created_at=r.created_at,
                     finished_at=r.finished_at)


def _choices(data: CalculateIn) -> list[lad.Choice]:
    return [lad.Choice(str(c.promotion_id), c.order, c.price, c.days) for c in data.steps]


@router.get("", response_model=Overview)
async def overview(tab: Tab = "all", search: str | None = Query(None, max_length=200),
                   user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Товары с акциями или лесенкой: «Пора действовать», «В лесенке», «Можно начать», «План устарел», «Подъём»."""
    res = await svc.overview(db, user.id, tab, search)
    now = svc._now()
    items = [OverviewRow(**{k: v for k, v in r.items() if k not in ("product", "next")}, product=_ref(r["product"]),
                         next=_todo(r["next"], now) if r["next"] else None) for r in res["items"]]
    return Overview(tab=tab, counts=res["counts"], items=items, settings=_settings(res["settings"]),
                    common_count=res["common_count"], own_count=res["own_count"])


@router.get("/settings", response_model=LadderSettings)
async def get_ladder_settings(user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    return _settings(svc.settings_of(await get_settings(db, user.id)))


@router.put("/settings", response_model=LadderSettings)
async def put_ladder_settings(data: LadderSettingsIn, user: User = Depends(get_current_store),
                              db: AsyncSession = Depends(get_db)):
    """Запас якоря, шаг ступени, защитный подъём. Не переданное не меняется."""
    try:
        return _settings(await svc.update_settings(db, user.id, data.model_dump(exclude_unset=True)))
    except svc.LadderError as exc:
        raise _fail(exc) from None


@router.get("/products/{product_id}", response_model=PlanOut)
async def product_plan(product_id: uuid.UUID, user: User = Depends(get_current_store),
                       db: AsyncSession = Depends(get_db)):
    """План товара: сохранённая версия, а если её нет — рекомендация сервиса."""
    try:
        plan = await svc.product_plan(db, user.id, product_id)
    except svc.LadderError as exc:
        raise _fail(exc) from None
    return plan_out(plan, svc.settings_of(await get_settings(db, user.id)), svc._now())


@router.post("/products/{product_id}/calculate", response_model=PlanOut, dependencies=[Depends(audit.read_only)])
async def calculate(product_id: uuid.UUID, data: CalculateIn, user: User = Depends(get_current_store),
                    db: AsyncSession = Depends(get_db)):
    """Расчёт плана по выбору владельца — без сохранения."""
    try:
        plan = await svc.product_plan(db, user.id, product_id, _choices(data))
    except svc.LadderError as exc:
        raise _fail(exc) from None
    return plan_out(plan, svc.settings_of(await get_settings(db, user.id)), svc._now())


@router.post("/products/{product_id}/save", response_model=PlanOut)
async def save(product_id: uuid.UUID, data: SaveIn, user: User = Depends(get_current_store),
               db: AsyncSession = Depends(get_db)):
    """Сохранить план — новая версия лесенки (первая — вместе с лесенкой)."""
    try:
        plan = await svc.save(db, user.id, product_id, _choices(data), data.note)
    except svc.LadderError as exc:
        raise _fail(exc) from None
    return plan_out(plan, svc.settings_of(await get_settings(db, user.id)), svc._now())


@router.post("/products/{product_id}/close", response_model=PlanOut)
async def close(product_id: uuid.UUID, data: CloseIn, user: User = Depends(get_current_store),
                db: AsyncSession = Depends(get_db)):
    """Закрыть лесенку товара — дата закрытия, история остаётся. В Ozon ничего не меняется."""
    try:
        plan = await svc.close(db, user.id, product_id, data.note)
    except svc.LadderError as exc:
        raise _fail(exc) from None
    return plan_out(plan, svc.settings_of(await get_settings(db, user.id)), svc._now())


@router.get("/products/{product_id}/history", response_model=HistoryOut)
async def history(product_id: uuid.UUID, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    res = await svc.history(db, user.id, product_id)
    closed = {lr.id: lr.closed_at for lr in res["ladders"]}
    return HistoryOut(
        versions=[VersionOut(id=v.id, no=v.no, created_at=v.created_at, reason=v.reason, note=v.note,
                             closed_at=closed.get(v.ladder_id)) for v in res["versions"]],
        actions=[action_out(a) for a in res["actions"]],
    )


@router.post("/actions/preview", response_model=PreviewOut, dependencies=[Depends(audit.read_only)])
async def preview_actions(data: PreviewIn, user: User = Depends(get_current_store),
                          db: AsyncSession = Depends(get_db)):
    """Что уйдёт в Ozon и можно ли — по каждому действию. Свежие данные из Ozon; в Ozon ничего не меняется."""
    items = [svc.Item(i.product_id, i.kind, i.promotion_id) for i in data.items]
    try:
        res = await svc.preview_actions(db, user.id, items)
    except svc.LadderError as exc:
        raise _fail(exc) from None
    return PreviewOut(**{**res, "items": [action_out(r) for r in res["items"]]})


@router.post("/actions/done", response_model=DoneOut)
async def mark_done(data: ActionItemIn, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """«Уже сделал в Ozon»: сверить действие со свежими данными Ozon и, если сделано, засчитать. В Ozon ничего не
    отправляется; сделанное — загрузка акций (или цен), чтобы «Что сделать» пересчиталось."""
    try:
        res = await svc.mark_done(db, user.id, svc.Item(data.product_id, data.kind, data.promotion_id))
    except svc.LadderError as exc:
        raise _fail(exc) from None
    note = None
    for kind in res["sync"]:
        try:
            await queue_sync(db, user.id, kind)
        except SyncAlreadyRunning:
            pass  # уже загружается — подхватит
        except QueueUnavailable:
            note = QUEUE_UNAVAILABLE
    return DoneOut(**res, sync_note=note)


@router.post("/actions/apply", response_model=ApplyOut)
async def apply_actions(data: ApplyIn, request: Request, user: User = Depends(get_current_store),
                        db: AsyncSession = Depends(get_db)):
    """Отправить предпросмотр в Ozon — один раз. Итог — по каждому действию."""
    try:
        res = await svc.apply_actions(db, user.id, data.batch_id, confirmed=data.confirmed,
                                      confirm_word=data.confirm_word, request=request)
    except svc.LadderError as exc:
        raise _fail(exc) from None
    await _refresh_alerts(db, user.id)
    return ApplyOut(batch_id=res["batch_id"], items=[action_out(r) for r in res["items"]], counts=res["counts"])


async def _refresh_alerts(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Сделанное уходит из напоминаний сразу, не дожидаясь проверки по расписанию."""
    import logging

    from app.services.anomalies import detect

    try:
        await detect(db, user_id, only=("ladder",))
    except Exception:
        await db.rollback()
        logging.getLogger(__name__).exception("Лесенка акций: напоминания после отправки не обновлены")


"""План общей цены товара в бустингах (шаг 9.2b): «Рекомендуемые акции → Общая цена».

Список товаров, план товара (сохранённый или рекомендация), расчёт без сохранения, «а если поставить …», сохранение
версии, закрытие, история; отправка — предпросмотр → применение один раз. Данные — текущего магазина."""
import logging
import uuid
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.engine import limit_price as lp
from app.engine import promo_ladder as lad
from app.engine.products import positive
from app.models.user import User
from app.schemas.limit_plan import (
    CheckOut,
    ExtraOut,
    HistoryStep,
    LevelOut,
    LimitActionOut,
    LimitApplied,
    LimitChoiceIn,
    LimitHistory,
    LimitOverview,
    LimitPlanOut,
    LimitPreview,
    LimitRow,
    LimitTodo,
    LimitVersionOut,
    OfferOut,
    StepOut,
)
from app.schemas.prices import PricePreview
from app.schemas.promo_ladder import ProductRef, TermOut
from app.services import audit, promo_terms
from app.services import limit_plan as svc
from app.services.stores import get_current_store

router = APIRouter(prefix="/limit-price", tags=["limit-price"])
log = logging.getLogger(__name__)


def _fail(exc: svc.PlanError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


def _ref(p) -> ProductRef:
    return ProductRef(id=p.id, offer_id=p.offer_id, name=p.name, ozon_sku=p.ozon_sku)


def _level(x: lp.Level | None, skip: frozenset[str] = frozenset()) -> LevelOut | None:
    if x is None:
        return None
    own = [o.key for o in x.inside if o.threshold == x.price]  # порог каких акций — эта цена
    return LevelOut(price=x.price, inside=[o.title for o in x.inside], boost=x.boost, boost_to=x.boost_to,
                    margin=x.margin, profit=x.profit, status=x.status, recommended=x.recommended,
                    skipped=bool(own) and skip.issuperset(own))


def _todo(t: svc.Todo | None) -> LimitTodo | None:
    return LimitTodo(kind=t.kind, goal=t.goal, price=t.price, reason=t.reason) if t else None


def _day(d: date) -> str:
    return f"{d:%d.%m}"


def _step(st: lp.PriceStep | None, choice: svc.Choice, titles: dict[str, str]) -> StepOut | None:
    if st is None:
        return None
    x = st.level
    changes = [f"с {_day(d)} — ещё и «{titles.get(k, k)}»" if joined else f"«{titles.get(k, k)}» закончится, с {_day(d)} — без неё"
               for d, k, joined in st.changes]
    return StepOut(price=st.price, enter=st.enter, exit=st.exit, kind=st.kind, inside=[o.title for o in x.inside],
                   joins=[titles.get(k, k) for k in st.joins], leaves=[titles.get(k, k) for k in st.leaves],
                   changes=changes, boost=x.boost, boost_to=x.boost_to, margin=x.margin, profit=x.profit,
                   status=x.status, days=choice.days.get(st.price), parts=max(len(st.path), 1))


def view_out(v: svc.View, now: datetime) -> LimitPlanOut:
    d, c, th = v.data, v.choice, v.th
    titles = {o.key: o.title for o in v.offers}
    offers = []
    for o in v.offers:
        promo, row = d.shared[o.key]
        items, top = promo_terms.of(promo, now, row)
        low, high = o.boost_at(o.threshold) if o.threshold is not None else (None, None)
        offers.append(OfferOut(
            promotion_id=promo.id, title=o.title, threshold=o.threshold, participating=o.participating,
            active=o.active_on(v.today), start=o.start, end=o.end, freeze=o.freeze, frozen=o.frozen_on(v.today),
            boost=low, boost_to=o.boost_max or high, auto_added=row.is_active and row.added_automatically,
            price_before_auto_add=positive(row.price_before_auto_add) if row.is_active else None, skip=o.key in c.skip,
            terms=[TermOut(**t.__dict__) for t in items], highlights=[TermOut(**t.__dict__) for t in top]))
    offers.sort(key=lambda o: (-(o.threshold or 0), o.title))
    checked = svc.check(v, now)
    return LimitPlanOut(
        product=_ref(d.product), price=d.price, old_price=d.old_price, cost=d.cost, on_hand=d.on_hand,
        target=th.target if th else None, floor=th.floor if th else None, floor_by=th.floor_by if th else None,
        offers=offers,
        extras=[ExtraOut(promotion_id=e.promo.id, title=e.promo.title, participating=e.row.is_active,
                         start=e.promo.date_from, end=e.promo.date_to, pct=e.pct, price=e.price, margin=e.margin)
                for e in v.extras],
        levels=[_level(x, c.skip) for x in v.levels], now=_level(v.now_level), mode=c.mode, own_price=c.price,
        hold_days=c.hold_days, steps=[_step(s, c, titles) for s in v.plan.steps], next=_step(v.plan.next, c, titles),
        end=v.plan.end, raise_blocked=v.plan.raise_blocked, todo=_todo(v.todo), has_plan=v.saved is not None,
        version_no=v.saved.version.no if v.saved else None, saved_at=v.saved.version.created_at if v.saved else None,
        stale=v.stale, check=CheckOut(**checked) if checked else None, problem=v.problem,
        own_count=len(d.promos))


def _choice(data: LimitChoiceIn) -> svc.Choice:
    return svc.Choice(data.mode, data.price if data.mode == svc.SINGLE else None, data.hold_days,
                      {k.quantize(lad.CENT): n for k, n in data.days.items()}, frozenset(str(k) for k in data.skip))


@router.get("", response_model=LimitOverview)
async def overview(user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Товары, у которых есть акции с общей ценой."""
    res = await svc.overview(db, user.id)
    items = [LimitRow(**{**r, "product": _ref(r["product"]), "now": _level(r["now"]), "best": _level(r["best"]),
                         "todo": _todo(r["todo"])}) for r in res["items"]]
    return LimitOverview(items=items, counts=res["counts"], own_count=res["own_count"])


@router.get("/products/{product_id}", response_model=LimitPlanOut)
async def product_plan(product_id: uuid.UUID, user: User = Depends(get_current_store),
                       db: AsyncSession = Depends(get_db)):
    """План товара: сохранённый, а если его нет — рекомендация сервиса."""
    try:
        return view_out(await svc.product_view(db, user.id, product_id), svc._now())
    except svc.PlanError as exc:
        raise _fail(exc) from None


@router.get("/products/{product_id}/level", response_model=LevelOut)
async def level(product_id: uuid.UUID, price: Decimal = Query(gt=0, max_digits=12, decimal_places=2),
                user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """«А если поставить …»: в каких акциях окажется товар и сколько останется с продажи."""
    try:
        v = await svc.product_view(db, user.id, product_id)
    except svc.PlanError as exc:
        raise _fail(exc) from None
    return _level(lp.level_at(price, v.offers, v.today, v.data.econ, v.th))


@router.post("/products/{product_id}/calculate", response_model=LimitPlanOut, dependencies=[Depends(audit.read_only)])
async def calculate(product_id: uuid.UUID, data: LimitChoiceIn, user: User = Depends(get_current_store),
                    db: AsyncSession = Depends(get_db)):
    """План по выбору владельца — без сохранения."""
    try:
        return view_out(await svc.product_view(db, user.id, product_id, _choice(data)), svc._now())
    except svc.PlanError as exc:
        raise _fail(exc) from None


@router.post("/products/{product_id}/save", response_model=LimitPlanOut)
async def save(product_id: uuid.UUID, data: LimitChoiceIn, user: User = Depends(get_current_store),
               db: AsyncSession = Depends(get_db)):
    """Сохранить план — новая версия. В Ozon ничего не отправляется."""
    try:
        return view_out(await svc.save(db, user.id, product_id, _choice(data)), svc._now())
    except svc.PlanError as exc:
        raise _fail(exc) from None


@router.post("/products/{product_id}/close", response_model=LimitPlanOut)
async def close(product_id: uuid.UUID, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Закрыть план товара: история остаётся, в Ozon ничего не меняется."""
    try:
        return view_out(await svc.close(db, user.id, product_id), svc._now())
    except svc.PlanError as exc:
        raise _fail(exc) from None


@router.get("/products/{product_id}/history", response_model=LimitHistory)
async def history(product_id: uuid.UUID, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    res = await svc.history(db, user.id, product_id)
    return LimitHistory(
        versions=[LimitVersionOut(no=v.no, created_at=v.created_at, mode=v.mode, closed_at=closed,
                                  steps=[HistoryStep(price=s.price, enter=s.enter_day, exit=s.exit_day) for s in steps])
                  for v, closed, steps in res["versions"]],
        actions=[LimitActionOut(id=a.id, created_at=a.created_at, current=a.current, price=a.price, goal=a.goal,
                                status=a.status, message=a.message) for a in res["actions"]])


@router.post("/products/{product_id}/preview", response_model=LimitPreview, dependencies=[Depends(audit.read_only)])
async def preview(product_id: uuid.UUID, user: User = Depends(get_current_store), db: AsyncSession = Depends(get_db)):
    """Что уйдёт в Ozon по плану. Цена и пороги — свежие из Ozon; там ничего не меняется."""
    try:
        res = await svc.preview(db, user.id, product_id)
    except svc.PlanError as exc:
        raise _fail(exc) from None
    return LimitPreview(action_id=res["action"].id, goal=res["goal"], price=PricePreview(**res["price"]))


@router.post("/actions/{action_id}/apply", response_model=LimitApplied)
async def apply(action_id: uuid.UUID, request: Request, user: User = Depends(get_current_store),
                db: AsyncSession = Depends(get_db)):
    """Отправить предпросмотр в Ozon — один раз. Через несколько минут акции загрузятся сами — сверим участие."""
    try:
        row = await svc.apply(db, user.id, action_id, request)
    except svc.PlanError as exc:
        raise _fail(exc) from None
    try:
        await run_in_threadpool(_recheck, user.id)
    except Exception:  # цена уже в Ozon; акции загрузятся по расписанию или кнопкой «Обновить»
        log.exception("План общей цены: проверку участия не поставили в очередь")
    return LimitApplied(message=row.message or "Отправлено в Ozon.")


def _recheck(user_id: uuid.UUID) -> None:
    """Вынесено отдельно — в тестах подменяется."""
    from app.tasks.sync import recheck_promotions_later

    recheck_promotions_later(str(user_id))

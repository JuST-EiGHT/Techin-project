"""План общей цены товара в бустингах (шаг 9.2b, docs/prompts/9.2b_limit_price.md): расчёт, версии, отправка.

У «Эластичного» и «Максимальных бустингов» предельная цена одна, поэтому действие тоже одно — изменить цену товара (6.2).
Сервис только предлагает, отправляет владелец:
1. Предпросмотр (`preview`): план сохранён и не устарел; цена и пороги — свежие из Ozon и совпадают с данными сервиса;
   проверки §8 — `price_updater.preview`.
2. Применение (`apply`): по номеру предпросмотра, один раз (статус меняется условным UPDATE); Ozon проверяется ещё раз.
   Сама отправка и журнал — `price_updater.apply`.
3. После загрузки акций сверяем, вошёл ли товар и вышел ли, как обещали (`check`).

Дни ступеней идут от того, с какого дня стоит цена в Ozon (`price_since`): опоздали со ступенью — следующие сдвигаются
сами, цикл прошёл — начинается заново. Поэтому план устаревает только от данных: порог или даты акции, новая акция,
граница прибыли. История не удаляется (правило 12). Данные — текущего магазина.
"""
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import limit_price as lp
from app.engine import promo_ladder as lad
from app.engine.products import positive
from app.integrations.ozon.client import OzonClient
from app.integrations.ozon.errors import (
    OzonAPIError,
    OzonAuthError,
    OzonNotConfiguredError,
)
from app.integrations.ozon.factory import get_ozon_client
from app.models.limit_plan import (
    SINGLE,
    STEPS,
    LimitPlan,
    LimitPlanAction,
    LimitPlanStep,
    LimitPlanVersion,
)
from app.models.product import Product, ProductPrice
from app.models.promo_ladder import (
    APPLIED,
    BLOCKED,
    FAILED,
    PREVIEW,
    REJECTED,
    SENDING,
    STALE,
    UNKNOWN,
)
from app.models.promotion import Promotion, PromotionProduct
from app.schemas.sync import utc
from app.services import limit_price, price_updater
from app.services import promo_ladder as ladder
from app.services.promo_ladder import LadderError as PlanError
from app.services.promo_ladder import ProductData, _s, _t
from app.services.sync import promotions as psync

PREVIEW_TTL = timedelta(minutes=15)
CHECK_AFTER = timedelta(minutes=3)  # Ozon обрабатывает цену 1–3 минуты: раньше участие сверять рано
CHECK_FOR = timedelta(days=7)
MAX_STEP_DAYS = 60
HOLD, RAISE, LOWER, RESTORE = "hold", "raise", "lower", "restore"
TABS = ("due", "active", "can_start", "stale", "all")


@dataclass(frozen=True)
class Choice:
    """Что выбрал владелец: ступени по порогам или одна цена (своя или рекомендуемая)."""

    mode: str = STEPS
    price: Decimal | None = None
    hold_days: int = 3
    days: dict[Decimal, int] = field(default_factory=dict)
    skip: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Todo:
    """Что сделать сейчас: hold — ничего, цена уже по плану."""

    kind: str  # hold | raise | lower | restore
    goal: Decimal  # какой цене быть
    price: Decimal  # какую ставить сейчас: за раз — не больше 20 %
    reason: str


@dataclass(frozen=True)
class Extra:
    """Акция со скидкой от общей цены («Дополнительная скидка», промокод): своей цены нет."""

    promo: Promotion
    row: PromotionProduct
    pct: Decimal | None
    price: Decimal | None  # цена со скидкой
    margin: Decimal | None


@dataclass
class Saved:
    """Открытый план товара: последняя версия и то, что нужно, чтобы продолжить цикл."""

    plan: LimitPlan
    version: LimitPlanVersion
    price_since: datetime | None  # с какого момента стоит нынешняя цена; None — дольше, чем есть снимков
    last: LimitPlanAction | None  # последняя принятая Ozon отправка


@dataclass
class View:
    data: ProductData
    offers: list[lp.Offer]
    th: lad.Thresholds | None
    choice: Choice
    levels: list[lp.Level]
    now_level: lp.Level | None  # при нынешней цене
    plan: lp.PricePlan
    todo: Todo | None
    extras: list[Extra]
    saved: Saved | None
    stale: list[str]
    problem: str | None
    today: date


def _now() -> datetime:
    return datetime.now(UTC)


def _dec(v) -> Decimal | None:
    try:
        return None if v is None else Decimal(str(v))
    except InvalidOperation:
        return None


# ── данные ──
@dataclass
class Context:
    ladder: ladder.Context
    saved: dict[uuid.UUID, Saved]

    @property
    def now(self) -> datetime:
        return self.ladder.now


async def load(db: AsyncSession, user_id: uuid.UUID, product_ids: list[uuid.UUID] | None = None,
               now: datetime | None = None) -> Context:
    ctx = await ladder.load(db, user_id, product_ids, now)
    q = select(LimitPlan).where(LimitPlan.user_id == user_id, LimitPlan.closed_at.is_(None))
    if product_ids is not None:
        q = q.where(LimitPlan.product_id.in_(product_ids))
    plans = {p.id: p for p in (await db.execute(q)).scalars()}
    if missing := {p.product_id for p in plans.values()} - set(ctx.products):  # план есть, а акций уже нет
        more = await ladder.load(db, user_id, list(missing), ctx.now)
        ctx.products.update(more.products)
    if not plans:
        return Context(ctx, {})
    versions: dict[uuid.UUID, LimitPlanVersion] = {}
    for v in (await db.execute(select(LimitPlanVersion).where(LimitPlanVersion.plan_id.in_(plans))
                               .order_by(LimitPlanVersion.no))).scalars():
        versions[v.plan_id] = v
    pids = [p.product_id for p in plans.values()]
    since = await price_since(db, pids)
    last: dict[uuid.UUID, LimitPlanAction] = {}
    for a in (await db.execute(select(LimitPlanAction).where(
            LimitPlanAction.product_id.in_(pids), LimitPlanAction.status == APPLIED,
            LimitPlanAction.finished_at >= ctx.now - timedelta(days=60)).order_by(LimitPlanAction.finished_at))).scalars():
        last[a.product_id] = a
    return Context(ctx, {p.product_id: Saved(p, versions[p.id], since.get(p.product_id), last.get(p.product_id))
                         for p in plans.values() if p.id in versions})


async def price_since(db: AsyncSession, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime | None]:
    """С какого снимка цена та же, что в последнем. None — другой цены в истории нет."""
    rows = await db.execute(select(ProductPrice.product_id, ProductPrice.snapshot_at, ProductPrice.price).where(
        ProductPrice.product_id.in_(product_ids)).order_by(ProductPrice.product_id, ProductPrice.snapshot_at))
    out: dict[uuid.UUID, datetime | None] = {}
    cur: dict[uuid.UUID, Decimal | None] = {}
    for pid, at, price in rows:
        if pid in cur and cur[pid] != price:
            out[pid] = utc(at)
        elif pid not in cur:
            out[pid] = None
        cur[pid] = price
    return out


def saved_choice(v: LimitPlanVersion) -> Choice:
    return Choice(v.mode, _dec(v.price), v.hold_days, {Decimal(k): int(d) for k, d in (v.days or {}).items()},
                  frozenset(v.skip or []))


def cycle_since(saved: Saved | None, choice: Choice, current: Decimal | None) -> date | None:
    """С какого дня стоит нынешняя ступень цикла; None — цикл начинается сейчас."""
    if saved is None or choice.mode != STEPS or saved.version.mode != STEPS or current is None:
        return None
    a = saved.last
    if a is not None and a.goal != a.price and a.price == current:  # подъём частями ещё не закончен
        return None
    started = utc(saved.version.cycle_from)
    if saved.price_since is not None and saved.price_since >= started:
        return saved.price_since.astimezone(lad.MSK).date()
    return started.astimezone(lad.MSK).date() if saved.version.cycle_kept else None


# ── расчёт ──
def build(data: ProductData, saved: Saved | None, s: lad.Settings, now: datetime, choice: Choice | None = None) -> View:
    """План товара: по выбору choice, иначе сохранённый, иначе — рекомендация (ступени по порогам)."""
    today = now.astimezone(lad.MSK).date()
    shared = list(data.shared.values())
    offers = [limit_price.to_offer(p, r) for p, r in shared if lp.is_common_price(p.title, p.action_type)]
    own_choice = choice is not None
    if choice is None:
        choice = saved_choice(saved.version) if saved else Choice(hold_days=s.hold_days)
    th = lad.thresholds(data.econ, s) if data.econ is not None else None
    problem = None
    if data.econ is None:
        problem = "Нет данных для расчёта цены: " + " ".join(data.missing or ["нет себестоимости или комиссии."])
    elif th is None:
        problem = "Комиссии и расходы больше цены: прибыли не будет ни при какой цене. Проверьте расходы в расчёте цены."
    elif data.price is None:
        problem = "Нет цены товара из Ozon — обновите товары."
    args = (data.price, now, data.econ, th)
    if choice.mode == SINGLE:
        plan = lp.hold(offers, *args, price=choice.price, skip=choice.skip)
    else:
        plan = lp.plan(offers, *args, choice.hold_days, skip=choice.skip, days=choice.days,
                       since=cycle_since(saved, choice, data.price))
    levels = lp.levels(offers, today, data.econ, th)
    now_level = lp.level_at(data.price, offers, today, data.econ, th) if data.price is not None else None
    todo = None if problem else find_todo(data, offers, plan, choice, th, today)
    goal = todo.goal if todo else data.price
    extras = [_extra(p, r, goal, data.econ) for p, r in shared if not lp.is_common_price(p.title, p.action_type)]
    stale = staleness(saved.version, offers, th, today) if saved is not None and not own_choice else []
    return View(data, offers, th, choice, levels, now_level, plan, todo, extras, saved, stale, problem, today)


def _extra(p: Promotion, r: PromotionProduct, price: Decimal | None, econ: lad.Econ | None) -> Extra:
    pct = positive(p.discount_value) if "PERCENT" in (p.discount_type or "").upper() else None
    if pct is None or pct >= 100 or price is None:
        return Extra(p, r, pct, None, None)
    paid = (price * (1 - pct / lad.HUNDRED)).quantize(lad.CENT)
    return Extra(p, r, pct, paid, econ.margin(paid) if econ else None)


def find_todo(data: ProductData, offers: list[lp.Offer], plan: lp.PricePlan, choice: Choice, th: lad.Thresholds,
              today: date) -> Todo | None:
    """Какой цене быть сегодня. План на сегодня цены не даёт (акций нет или все пороги ниже границы) — не продавать
    дешевле цели якоря: после конца акции Ozon цену сам не поднимает."""
    cur = data.price
    if cur is None:
        return None
    step = plan.steps[0] if plan.steps and plan.steps[0].enter <= today else None
    if step is not None or (choice.mode == SINGLE and choice.price is not None):
        goal = step.price if step is not None else choice.price
        if goal == cur:
            return Todo(HOLD, goal, goal, "Цена в Ozon — как по плану.")
        inside = [o.title for o in offers if o.threshold is not None and goal <= o.threshold and o.active_on(today)]
        where = ("Товар будет в акциях: " + ", ".join(f"«{t}»" for t in inside) + ".") if inside else (
            "При этой цене товар не участвует ни в одном бустинге.")
        return Todo(RAISE if goal > cur else LOWER, goal, lp.next_price(cur, goal), where)
    goal = th.anchor or th.target
    if goal is None or cur >= goal:
        return None
    if any(o.participating and o.active_on(today) and o.frozen_on(today) for o in offers):
        return None  # заморозка: поднять Ozon не даст, причина — в raise_blocked
    live = [o for o in offers if o.active_on(today) and o.threshold is not None]
    why = ("Все пороги акций ниже вашей границы — участвовать невыгодно." if live
           else "Акций с общей ценой сейчас нет, а сама цена после акции не поднимается.")
    return Todo(RESTORE, goal, lp.next_price(cur, goal), f"{why} Верните цену к целевой с запасом.")


def basis_of(offers: list[lp.Offer], th: lad.Thresholds | None, price: Decimal | None) -> dict:
    return {"price": _s(price), "floor": _s(th.floor) if th else None,
            "promos": {o.key: {"title": o.title, "threshold": _s(o.threshold), "end": _t(o.end)} for o in offers}}


def staleness(v: LimitPlanVersion, offers: list[lp.Offer], th: lad.Thresholds | None, today: date) -> list[str]:
    """Что изменилось с сохранения: пороги, даты, новая акция, граница прибыли. Акция закончилась в срок — не причина."""
    was, out = v.basis.get("promos") or {}, []
    floor = th.floor if th else None
    now_keys = {o.key for o in offers}
    for o in offers:
        b = was.get(o.key)
        if b is None:
            if o.threshold is not None and floor is not None and o.threshold >= floor:
                out.append(f"Новая акция «{o.title}»: порог {lad.rub(o.threshold)}.")
            continue
        if b.get("threshold") != _s(o.threshold):
            out.append(f"«{o.title}»: порог был {lad._val(b.get('threshold'))}, стал {lad._val(_s(o.threshold))}.")
        if b.get("end") != _t(o.end):
            out.append(f"«{o.title}»: Ozon изменил дату окончания.")
    for key, b in was.items():
        end = datetime.fromisoformat(b["end"]).astimezone(lad.MSK).date() if b.get("end") else None
        if key not in now_keys and (end is None or end > today):
            out.append(f"«{b.get('title')}»: товара больше нет среди участников и кандидатов.")
    before = _dec(v.basis.get("floor"))
    if floor is not None and before is not None:
        moved = [o for o in offers if o.threshold is not None and (o.threshold < before) != (o.threshold < floor)]
        if moved:
            out.append(f"Нижняя граница цены была {lad.rub(before)}, стала {lad.rub(floor)} — подходящие пороги изменились.")
    return out


def check(view: View, now: datetime) -> dict | None:
    """Вошёл ли товар и вышел ли, как обещали при последней отправке. None — сверять нечего."""
    a = view.saved.last if view.saved else None
    if a is None or not a.expected or now - utc(a.finished_at) > CHECK_FOR or view.data.price != a.price:
        return None
    rows = [(p, r) for p, r in view.data.shared.values() if str(p.id) in a.expected]
    if not rows:
        return None
    if min(utc(r.synced_at) for _, r in rows) < utc(a.finished_at) + CHECK_AFTER:
        return {"status": "pending", "texts": []}
    texts = [f"«{p.title}»: ждали, что товар {'войдёт' if a.expected[str(p.id)] else 'выйдет'}, а в Ozon он "
             f"{'не участвует' if a.expected[str(p.id)] else 'ещё участвует'}."
             for p, r in rows if r.is_active != a.expected[str(p.id)]]
    return {"status": "differs" if texts else "ok", "texts": texts}


# ── чтение ──
async def product_view(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID, choice: Choice | None = None,
                       now: datetime | None = None) -> View:
    product = await db.get(Product, product_id)
    if product is None or product.user_id != user_id:
        raise PlanError(404, "Товар не найден")
    ctx = await load(db, user_id, [product_id], now)
    view = build(ctx.ladder.products[product_id], ctx.saved.get(product_id), ctx.ladder.settings, ctx.now, choice)
    if choice is not None:
        validate(choice, view)
    return view


def validate(choice: Choice, view: View) -> None:
    if choice.mode not in (STEPS, SINGLE):
        raise PlanError(400, "Неизвестный вид плана.")
    if choice.price is not None and choice.price <= 0:
        raise PlanError(400, "Цена — число больше 0.")
    if any(not 1 <= d <= MAX_STEP_DAYS for d in (choice.hold_days, *choice.days.values())):
        raise PlanError(400, f"Срок ступени — от 1 до {MAX_STEP_DAYS} дней.")
    if choice.skip - {o.key for o in view.offers}:
        raise PlanError(400, "Среди выбранных — акция, где товара нет среди участников и кандидатов. Обновите акции.")


def summary(view: View, now: datetime) -> dict:
    d, best = view.data, next((x for x in view.levels if x.recommended), None)
    has_plan = view.saved is not None
    todo = view.todo if view.todo and view.todo.kind != HOLD else None
    following = next((s for s in (*view.plan.steps, view.plan.next) if s and s.enter > view.today), None)
    return {
        "product": d.product, "price": d.price, "offers": len([o for o in view.offers if o.active_on(view.today)]),
        "inside": sum(o.participating for o in view.offers), "now": view.now_level, "best": best,
        "has_plan": has_plan, "mode": view.choice.mode if has_plan else None, "todo": todo,
        "next_day": following.enter if following and has_plan else None,
        "next_price": following.price if following and has_plan else None,
        "stale": bool(view.stale), "problem": view.problem, "can_start": not has_plan and best is not None,
        "due": has_plan and todo is not None,
    }


async def overview(db: AsyncSession, user_id: uuid.UUID, now: datetime | None = None) -> dict:
    """Товары с акциями общей цены или открытым планом. Вкладки и поиск — на странице."""
    ctx = await load(db, user_id, now=now)
    products = ctx.ladder.products
    rows = [summary(build(d, ctx.saved.get(pid), ctx.ladder.settings, ctx.now), ctx.now)
            for pid, d in products.items() if d.shared or pid in ctx.saved]
    rows.sort(key=lambda r: (not r["due"], not r["has_plan"], (r["product"].name or "").lower()))
    own = sum(bool(d.promos or d.version or d.raise_state) for d in products.values())
    counts = {"all": len(rows), "due": sum(r["due"] for r in rows), "active": sum(r["has_plan"] for r in rows),
              "can_start": sum(r["can_start"] for r in rows), "stale": sum(r["stale"] for r in rows)}
    return {"items": rows, "counts": counts, "own_count": own}


# ── сохранить и закрыть ──
async def save(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID, choice: Choice) -> View:
    """Новая версия плана (первая — вместе с планом)."""
    view = await product_view(db, user_id, product_id, choice)
    if view.problem:
        raise PlanError(400, view.problem)
    if not view.offers:
        raise PlanError(400, "У товара нет акций с общей ценой — план строить не из чего.")
    now, saved = _now(), view.saved
    if saved is None:
        plan = LimitPlan(id=uuid.uuid4(), user_id=user_id, product_id=product_id, created_at=now)
        db.add(plan)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise PlanError(409, "У товара уже есть план — обновите страницу.") from exc
        no = 1
    else:
        plan, no = saved.plan, saved.version.no + 1
    first = view.plan.steps[0] if view.plan.steps else None
    cycle_from, kept = now, choice.mode == STEPS and first is not None and first.kind == lp.KEEP
    if choice.mode == STEPS and saved is not None and saved.version.mode == STEPS:  # правка не сбрасывает цикл
        cycle_from, kept = saved.version.cycle_from, saved.version.cycle_kept
    version = LimitPlanVersion(
        id=uuid.uuid4(), plan_id=plan.id, no=no, created_at=now, mode=choice.mode,
        price=choice.price if choice.mode == SINGLE else None, hold_days=choice.hold_days,
        days={_s(k): d for k, d in choice.days.items()}, skip=sorted(choice.skip), cycle_from=cycle_from,
        cycle_kept=kept, basis=basis_of(view.offers, view.th, view.data.price))
    db.add(version)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise PlanError(409, "План уже сохранили в другом окне — обновите страницу.") from exc
    for n, st in enumerate(view.plan.steps, start=1):
        lv = st.level
        db.add(LimitPlanStep(id=uuid.uuid4(), version_id=version.id, no=n, price=st.price, enter_day=st.enter,
                             exit_day=st.exit, margin=lv.margin, profit=lv.profit, boost=lv.boost,
                             promotions=[o.key for o in lv.inside]))
    await db.commit()
    return await product_view(db, user_id, product_id)


async def close(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID) -> View:
    plan = await db.scalar(select(LimitPlan).where(
        LimitPlan.user_id == user_id, LimitPlan.product_id == product_id, LimitPlan.closed_at.is_(None)))
    if plan is None:
        raise PlanError(404, "У товара нет плана общей цены.")
    plan.closed_at = _now()
    await db.commit()
    return await product_view(db, user_id, product_id)


async def history(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID, limit: int = 20) -> dict:
    """Версии и отправки товара — новые первыми."""
    versions = (await db.execute(
        select(LimitPlanVersion, LimitPlan.closed_at).join(LimitPlan, LimitPlan.id == LimitPlanVersion.plan_id)
        .where(LimitPlan.user_id == user_id, LimitPlan.product_id == product_id)
        .order_by(LimitPlanVersion.created_at.desc()).limit(limit))).all()
    steps: dict[uuid.UUID, list[LimitPlanStep]] = {}
    for s in (await db.execute(select(LimitPlanStep).where(LimitPlanStep.version_id.in_([v.id for v, _ in versions]))
                               .order_by(LimitPlanStep.no))).scalars():
        steps.setdefault(s.version_id, []).append(s)
    actions = (await db.execute(select(LimitPlanAction).where(
        LimitPlanAction.user_id == user_id, LimitPlanAction.product_id == product_id,
        LimitPlanAction.status.notin_((PREVIEW, BLOCKED))).order_by(LimitPlanAction.created_at.desc())
        .limit(limit))).scalars().all()
    return {"versions": [(v, closed, steps.get(v.id, [])) for v, closed in versions], "actions": actions}


# ── отправка ──
async def ozon_state(db: AsyncSession, client: OzonClient, data: ProductData) -> dict:
    """Цена товара и пороги акций с общей ценой прямо сейчас из Ozon."""
    fresh = (await price_updater.fresh_prices(db, client, [data.product]))[data.product.id]
    out: dict = {"price": _s(positive(fresh.price) if fresh else None), "promos": {}}
    keys = {p.ozon_action_id: str(p.id) for p, _ in data.shared.values()}
    now, pid = _now(), data.product.ozon_product_id
    for a in await psync.fetch_actions(client):
        end, action = psync.parse_dt(a.get("date_end")), psync.to_id(a.get("id"))
        if not action or not lp.is_common_price(a.get("title"), a.get("action_type")) or (end is not None and end <= now):
            continue
        for path in (psync.PRODUCTS_PATH, psync.CANDIDATES_PATH):
            items = await psync.fetch_action_products(client, path, action)
            it = next((x for x in items if psync.to_id(x.get("id") or x.get("product_id")) == pid), None)
            if it is not None:
                out["promos"][keys.get(action) or f"ozon:{action}"] = {
                    "title": a.get("title") or f"Акция #{action}", "end": _t(end),
                    "freeze": _t(psync.parse_dt(a.get("freeze_date"))),
                    "threshold": _s(positive(psync.money(it.get("max_action_price"))))}
                break
    return out


def db_state(view: View) -> dict:
    """То же — по данным сервиса."""
    return {"price": _s(view.data.price), "promos": {
        o.key: {"title": o.title, "end": _t(o.end), "freeze": _t(o.freeze), "threshold": _s(o.threshold)}
        for o in view.offers}}


def state_diff(was: dict, now: dict) -> list[str]:
    out = []
    if was.get("price") != now.get("price"):
        out.append(f"Цена товара: была {lad._val(was.get('price'))}, сейчас {lad._val(now.get('price'))}.")
    a, b = was.get("promos") or {}, now.get("promos") or {}
    for key in sorted({*a, *b}, key=str):
        x, y = a.get(key), b.get(key)
        if y is None:
            out.append(f"«{x['title']}»: товара больше нет в этой акции и среди кандидатов.")
        elif x is None:
            out.append(f"Новая акция «{y['title']}»: порог {lad._val(y['threshold'])}.")
        else:
            if x["threshold"] != y["threshold"]:
                out.append(f"«{y['title']}»: порог был {lad._val(x['threshold'])}, стал {lad._val(y['threshold'])}.")
            if x["end"] != y["end"] or x["freeze"] != y["freeze"]:
                out.append(f"«{y['title']}»: Ozon изменил даты акции.")
    return out


async def preview(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID) -> dict:
    """Что уйдёт в Ozon по плану и можно ли. Сверка со свежими порогами; в Ozon ничего не меняется."""
    view = await product_view(db, user_id, product_id)
    if view.saved is None:
        raise PlanError(400, "Сначала сохраните план — цена отправляется по сохранённому плану.")
    if view.stale:
        raise PlanError(409, "План устарел — проверьте и сохраните его заново: " + " ".join(view.stale))
    if view.problem:
        raise PlanError(400, view.problem)
    todo = view.todo
    if todo is None or todo.kind == HOLD:
        raise PlanError(409, "Сейчас отправлять нечего: цена в Ozon уже по плану. Обновите страницу.")
    try:
        async with await get_ozon_client(user_id, db) as client:
            fresh = await ozon_state(db, client, view.data)
    except OzonNotConfiguredError as exc:
        raise PlanError(400, exc.message) from exc
    except OzonAuthError as exc:
        raise PlanError(403, f"{exc.message}. Проверьте права API-ключа.") from exc
    except OzonAPIError as exc:
        raise PlanError(502, f"Не удалось проверить пороги в Ozon: {exc.message}. Попробуйте через минуту.") from exc
    if changes := state_diff(db_state(view), fresh):
        await db.commit()  # свежий снимок цены — в историю
        raise PlanError(409, "В Ozon уже не так, как в сервисе, — нажмите «Обновить» вверху страницы: " + " ".join(changes))
    try:
        pv = await price_updater.preview(db, user_id, view.data.product, todo.price, "План общей цены в бустингах")
    except price_updater.PriceUpdateError as exc:
        raise PlanError(exc.status_code, exc.message) from exc
    now = _now()
    row = LimitPlanAction(
        id=uuid.uuid4(), user_id=user_id, product_id=product_id, version_id=view.saved.version.id,
        current=view.data.price, price=todo.price, goal=todo.goal, created_at=now, expires_at=now + PREVIEW_TTL,
        status=BLOCKED if pv["errors"] else PREVIEW, errors=pv["errors"] or None, warnings=pv["warnings"] or None,
        fresh=fresh, price_change_id=pv["preview_id"],
        expected={o.key: todo.price <= o.threshold for o in view.offers
                  if o.threshold is not None and o.active_on(view.today)})
    db.add(row)
    await db.commit()
    return {"action": row, "goal": todo.goal, "price": pv}


async def apply(db: AsyncSession, user_id: uuid.UUID, action_id: uuid.UUID, request: Request | None = None
                ) -> LimitPlanAction:
    """Отправить предпросмотр в Ozon — ровно один раз."""
    row = await db.get(LimitPlanAction, action_id)
    if row is None or row.user_id != user_id:
        raise PlanError(404, "Предпросмотр не найден — рассчитайте ещё раз.")
    if row.status == BLOCKED:
        raise PlanError(400, "Предпросмотр показал ошибки — отправить нельзя. " + " ".join(row.errors or []))
    if row.status != PREVIEW:
        raise PlanError(409, "Этот предпросмотр уже отправляли — рассчитайте ещё раз.")
    if _now() > utc(row.expires_at):
        raise PlanError(410, "Предпросмотр устарел (действует 15 минут) — рассчитайте ещё раз.")
    claimed = await db.execute(update(LimitPlanAction).where(
        LimitPlanAction.id == row.id, LimitPlanAction.status == PREVIEW).values(status=SENDING))
    await db.commit()
    if claimed.rowcount != 1:
        raise PlanError(409, "Этот предпросмотр уже отправляют — обновите страницу.")
    await db.refresh(row)
    status, message, code = await _send(db, user_id, row, request)
    row = await db.get(LimitPlanAction, action_id)
    row.status, row.message, row.finished_at = status, message, _now()
    await db.commit()
    if status != APPLIED:
        raise PlanError(code, message)
    return row


async def _send(db: AsyncSession, user_id: uuid.UUID, row: LimitPlanAction, request: Request | None
                ) -> tuple[str, str, int]:
    latest = await db.scalar(select(func.max(LimitPlanVersion.no)).join(
        LimitPlan, LimitPlan.id == LimitPlanVersion.plan_id).where(
        LimitPlan.product_id == row.product_id, LimitPlan.closed_at.is_(None)))
    version = await db.get(LimitPlanVersion, row.version_id)
    plan = await db.get(LimitPlan, version.plan_id)
    if plan.closed_at is not None or version.no != latest:
        return STALE, "План изменили после предпросмотра — рассчитайте ещё раз. Ничего не отправили.", 409
    data = (await ladder.load(db, user_id, [row.product_id])).products[row.product_id]
    try:
        async with await get_ozon_client(user_id, db) as client:
            fresh = await ozon_state(db, client, data)
    except OzonAPIError as exc:
        return FAILED, f"Не удалось проверить пороги в Ozon: {exc.message}. Ничего не отправили.", 502
    if changes := state_diff(row.fresh or {}, fresh):
        return STALE, "В Ozon изменилось после предпросмотра — не отправили: " + " ".join(changes), 409
    try:
        res = await price_updater.apply(db, user_id, row.price_change_id, request)
    except price_updater.PriceUpdateError as exc:  # попытка и отказ уже в журнале (6.2)
        return {504: UNKNOWN, 502: FAILED, 403: FAILED}.get(exc.status_code, REJECTED), exc.message, exc.status_code
    return APPLIED, res["message"], 200

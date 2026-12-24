"""Лесенка акций (шаг 9.2, docs/PROMO_LADDER.md): данные товара, план и его версии, «Что сделать», отправка в Ozon.

Сервис только предлагает. Каждое действие отправляет владелец — кнопкой — и всегда одним путём:
1. Предпросмотр (`preview_actions`): действие должно быть в «Что сделать» товара. Если оно из плана — план не устарел.
   Свежие данные из Ozon — цена товара и состояние акции — совпадают с данными сервиса. Проверки — тем же кодом, что
   при ручном изменении: вход и выход — 4.3 (`promotion_actions`), цена без скидок — 6.2 (`price_updater` с
   проверками §8).
2. Применение (`apply_actions`) — по номеру списка, один раз:
   - больше 10 действий — подтверждение, больше 50 — слово «ПОДТВЕРЖДАЮ»;
   - перед каждой отправкой Ozon проверяется ещё раз: изменилось с предпросмотра — действие не отправляется;
   - сама отправка и журнал — 4.3 / 6.2;
   - действия того же товара после неудачи не отправляются.

Данные — текущего магазина. История не удаляется (правило 12): версии плана, отправки, закрытие — датой.
"""
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import price_calculator as calc
from app.engine import promo_ladder as lad
from app.engine.limit_price import OWN, is_common_price, own_known, price_kind
from app.engine.products import positive
from app.engine.promotions import is_boosting
from app.integrations.ozon.client import OzonClient
from app.integrations.ozon.errors import (
    OzonAPIError,
    OzonAuthError,
    OzonNotConfiguredError,
)
from app.integrations.ozon.factory import get_ozon_client
from app.models.limit_plan import LimitPlan
from app.models.product import Product
from app.models.promo_ladder import (
    APPLIED,
    BLOCKED,
    CREATED,
    EDITED,
    FAILED,
    OUTSIDE,
    PREVIEW,
    RECALCULATED,
    REJECTED,
    SENDING,
    SKIPPED,
    STALE,
    UNKNOWN,
    PromoLadder,
    PromoLadderAction,
    PromoLadderStep,
    PromoLadderVersion,
)
from app.models.promotion import Promotion, PromotionProduct
from app.models.user_settings import UserSettings
from app.schemas.sync import utc
from app.services import price_safety, price_updater, pricing
from app.services import promotion_actions as pa
from app.services.stocks import latest_stocks
from app.services.sync import promotions as psync
from app.services.sync.products import latest_prices
from app.services.user_settings import defaults, get_settings, low_margin

PLAN_TTL = timedelta(hours=24)  # план старше — «пересчитать» (п. 8)
PREVIEW_TTL = timedelta(minutes=15)
RAISE_KEEP = timedelta(days=30)  # подъём, в котором не было шага дольше, — закончился
MAX_ITEMS = price_safety.MAX_PRODUCTS  # действий в одном списке
CENT = Decimal("0.01")

TABS = ("due", "active", "can_start", "stale", "raise", "all")
SETTING_FIELDS = {  # поле лесенки → столбец user_settings
    "anchor_pct": "ladder_anchor_pct", "step_pct": "ladder_step_pct", "raise_target_pct": "ladder_raise_target_pct",
    "raise_step_pct": "ladder_raise_step_pct", "raise_every_days": "ladder_raise_every_days",
    "step_max_pct": "ladder_step_max_pct", "hold_days": "ladder_hold_days",
}
INT_FIELDS = {"raise_every_days", "hold_days"}
KIND_TITLES = {lad.JOIN: "Вход в акцию", lad.UPDATE: "Цена в акции", lad.LEAVE: "Выход из акции",
               lad.RAISE: "Подъём цены без скидок"}


class LadderError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code, self.message = status_code, message
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(UTC)


def _dec(v, default: Decimal) -> Decimal:
    return default if v is None else Decimal(v)


# ── настройки ──
def settings_of(s: UserSettings) -> lad.Settings:
    d = lad.Settings()
    return lad.Settings(
        anchor_pct=_dec(s.ladder_anchor_pct, d.anchor_pct), step_pct=_dec(s.ladder_step_pct, d.step_pct),
        raise_target_pct=_dec(s.ladder_raise_target_pct, d.raise_target_pct),
        raise_step_pct=_dec(s.ladder_raise_step_pct, d.raise_step_pct),
        raise_every_days=s.ladder_raise_every_days or d.raise_every_days,
        step_max_pct=_dec(s.ladder_step_max_pct, d.step_max_pct), hold_days=s.ladder_hold_days or d.hold_days,
    )


def settings_dict(s: lad.Settings) -> dict:
    return {key: getattr(s, key) for key in SETTING_FIELDS}


def _typed(key: str, v) -> Decimal | int:
    return int(v) if key in INT_FIELDS else Decimal(str(v))


async def update_settings(db: AsyncSession, user_id: uuid.UUID, changes: dict) -> lad.Settings:
    current = await db.get(UserSettings, user_id)
    if current is None:
        current = defaults(user_id)
        db.add(current)
    merged = settings_dict(settings_of(current)) | {k: v for k, v in changes.items() if v is not None}
    check = lad.Settings(**{k: _typed(k, v) for k, v in merged.items()})
    if (err := check.error()) is not None:
        raise LadderError(400, err)
    for key, column in SETTING_FIELDS.items():
        if key in changes:
            setattr(current, column, changes[key])
    await db.commit()
    return settings_of(current)


# ── данные товара ──
@dataclass
class ProductData:
    product: Product
    price: Decimal | None  # цена без скидок в Ozon
    old_price: Decimal | None
    cost: Decimal | None  # себестоимость с НДС на сегодня
    econ: lad.Econ | None
    missing: list[str]
    promos: list[lad.Promo]
    rows: dict[str, tuple[Promotion, PromotionProduct]]
    on_hand: int = 0
    ladder: PromoLadder | None = None
    version: PromoLadderVersion | None = None
    saved_steps: list[PromoLadderStep] = field(default_factory=list)
    raise_state: lad.RaiseState | None = None
    # 9.2b: акции, где своей цены нет (общая предельная или скидка от неё), — раздел «Общая цена»; лесенке не видны
    shared: dict[str, tuple[Promotion, PromotionProduct]] = field(default_factory=dict)
    limit_plan: bool = False  # ценой товара управляет план общей цены — защитный подъём не предлагаем
    last_no: int = 0  # последняя версия лесенки (version пуста, если все её ступени были в бустингах)

    def known(self, key: str) -> bool:
        """Тип акции определён — её можно рекомендовать."""
        p = self.rows[key][0]
        return own_known(p.title, p.action_type)


@dataclass
class Context:
    settings: lad.Settings
    products: dict[uuid.UUID, ProductData]
    now: datetime


def to_promo(promo: Promotion, row: PromotionProduct) -> lad.Promo:
    return lad.Promo(
        key=str(promo.id), title=promo.title, start=utc(promo.date_from), end=utc(promo.date_to),
        freeze=utc(promo.freeze_date), max_price=positive(row.max_action_price), participating=row.is_active,
        current_price=positive(row.action_price) if row.is_active else None, whole_stock=promo.whole_stock,
        boosting=is_boosting(promo.title, promo.action_type),
        common_price=is_common_price(promo.title, promo.action_type),
        since=utc(row.first_seen_at) if row.is_active else None,
        manual=row.is_active and not row.added_automatically,
    )


async def load(db: AsyncSession, user_id: uuid.UUID, product_ids: list[uuid.UUID] | None = None,
               now: datetime | None = None) -> Context:
    """Товары магазина, у которых есть акции (идущие или будущие) или открытая лесенка; product_ids — только эти."""
    now = now or _now()
    us = await get_settings(db, user_id)
    settings = settings_of(us)
    q = (select(PromotionProduct, Promotion).join(Promotion, Promotion.id == PromotionProduct.promotion_id)
         .where(Promotion.user_id == user_id, PromotionProduct.left_at.is_(None)))
    if product_ids is not None:
        q = q.where(PromotionProduct.product_id.in_(product_ids))
    every = (await db.execute(q)).all()
    own = {p.id: price_kind(p.title, p.action_type, p.is_voucher_action) == OWN for _, p in every}
    rows = [(r, p) for r, p in every if not (p.date_to is not None and utc(p.date_to) < now)]
    lq = select(PromoLadder).where(PromoLadder.user_id == user_id, PromoLadder.closed_at.is_(None))
    if product_ids is not None:
        lq = lq.where(PromoLadder.product_id.in_(product_ids))
    ladders = {lr.product_id: lr for lr in (await db.execute(lq)).scalars()}
    ids = set(product_ids) if product_ids is not None else {r.product_id for r, _ in rows} | set(ladders)
    products = [p for p in (await db.execute(select(Product).where(Product.user_id == user_id, Product.id.in_(ids))))
                .scalars()] if ids else []
    ctx = await pricing.load(db, user_id, products)
    low = low_margin(us)
    on_hand: dict[uuid.UUID, int] = {}
    for stock, product, _ in await latest_stocks(db, user_id):
        if product.id in ids:
            on_hand[product.id] = on_hand.get(product.id, 0) + max(stock.present or 0, 0)
    versions = await _latest_versions(db, [lr.id for lr in ladders.values()])
    limit_plans = set((await db.execute(select(LimitPlan.product_id).where(
        LimitPlan.user_id == user_id, LimitPlan.closed_at.is_(None)))).scalars())
    # ступени прежних планов в акциях без своей цены остаются в истории, но в план больше не входят (9.2b)
    gone = await _not_own(db, [st.promotion_id for _, steps in versions.values() for st in steps], own)
    states = await raise_states(db, user_id, [p.id for p in products], now)
    snaps = await latest_prices(db, [p.id for p in products])

    out: dict[uuid.UUID, ProductData] = {}
    by_product: dict[uuid.UUID, list[tuple[PromotionProduct, Promotion]]] = {}
    for r, p in rows:
        by_product.setdefault(r.product_id, []).append((r, p))
    for product in products:
        inputs = ctx.inputs(product)
        params = ctx.params(inputs)
        cost = (inputs.cost * inputs.supplier_vat).quantize(CENT, ROUND_HALF_UP) if inputs.cost is not None else None
        econ = None
        if params is not None:
            alpha, beta = calc.coefficients(params)
            econ = lad.Econ(alpha, beta, target_margin=ctx.target_margin_pct, low_margin=low,
                            cost_floor=price_safety.cost_floor(cost) if cost is not None else None,
                            min_profit=ctx.min_profit)
        snap = snaps.get(product.id)
        items = sorted(by_product.get(product.id, []), key=lambda x: (utc(x[1].date_from) or now, x[1].title))
        ladder = ladders.get(product.id)
        version, steps = versions.get(ladder.id, (None, [])) if ladder else (None, [])
        last_no = version.no if version is not None else 0
        steps = [st for st in steps if st.promotion_id not in gone]
        out[product.id] = ProductData(
            product=product, price=positive(snap.price) if snap else None,
            old_price=positive(snap.old_price) if snap else None, cost=cost, econ=econ, missing=list(inputs.missing),
            promos=[to_promo(p, r) for r, p in items if own[p.id]],
            rows={str(p.id): (p, r) for r, p in items if own[p.id]},
            shared={str(p.id): (p, r) for r, p in items if not own[p.id]},
            on_hand=on_hand.get(product.id, 0), ladder=ladder, version=version if steps else None, saved_steps=steps,
            raise_state=states.get(product.id), limit_plan=product.id in limit_plans, last_no=last_no,
        )
    return Context(settings, out, now)


async def _not_own(db: AsyncSession, ids: list[uuid.UUID], own: dict[uuid.UUID, bool]) -> set[uuid.UUID]:
    """Акции из ids, где своей цены нет."""
    out = {i for i in ids if own.get(i) is False}
    if rest := {i for i in ids if i not in own}:
        for p in (await db.execute(select(Promotion).where(Promotion.id.in_(rest)))).scalars():
            if price_kind(p.title, p.action_type, p.is_voucher_action) != OWN:
                out.add(p.id)
    return out


async def _latest_versions(db: AsyncSession, ladder_ids: list[uuid.UUID]
                           ) -> dict[uuid.UUID, tuple[PromoLadderVersion, list[PromoLadderStep]]]:
    if not ladder_ids:
        return {}
    versions = (await db.execute(select(PromoLadderVersion).where(PromoLadderVersion.ladder_id.in_(ladder_ids))
                                 .order_by(PromoLadderVersion.no))).scalars().all()
    last = {v.ladder_id: v for v in versions}
    steps = (await db.execute(select(PromoLadderStep).where(
        PromoLadderStep.version_id.in_([v.id for v in last.values()])))).scalars().all()
    by_version: dict[uuid.UUID, list[PromoLadderStep]] = {}
    for s in steps:
        by_version.setdefault(s.version_id, []).append(s)
    return {lid: (v, sorted(by_version.get(v.id, []), key=lambda s: (s.group_no, s.position)))
            for lid, v in last.items()}


async def raise_states(db: AsyncSession, user_id: uuid.UUID, product_ids: list[uuid.UUID], now: datetime
                       ) -> dict[uuid.UUID, lad.RaiseState]:
    """Идущий защитный подъём: шаги, которые Ozon принял, без перерыва дольше RAISE_KEEP. Начало — цена и зачёркнутая
    перед первым шагом."""
    if not product_ids:
        return {}
    rows = (await db.execute(select(PromoLadderAction).where(
        PromoLadderAction.user_id == user_id, PromoLadderAction.product_id.in_(product_ids),
        PromoLadderAction.kind == lad.RAISE, PromoLadderAction.status.in_((APPLIED, OUTSIDE)),
    ).order_by(PromoLadderAction.finished_at))).scalars().all()
    out: dict[uuid.UUID, lad.RaiseState] = {}
    seq: dict[uuid.UUID, list[PromoLadderAction]] = {}
    for r in rows:
        chain = seq.setdefault(r.product_id, [])
        if chain and utc(r.finished_at) - utc(chain[-1].finished_at) > RAISE_KEEP:
            chain.clear()
        chain.append(r)
    for pid, chain in seq.items():
        last = chain[-1]
        if now - utc(last.finished_at) > RAISE_KEEP or chain[0].current is None:
            continue
        start_old = (chain[0].fresh or {}).get("old_price")
        out[pid] = lad.RaiseState(Decimal(chain[0].current), Decimal(start_old) if start_old else None,
                                  utc(last.finished_at))
    return out


# ── план ──
@dataclass
class Plan:
    data: ProductData
    th: lad.Thresholds | None
    choices: list[lad.Choice]
    steps: list[lad.Step]
    outside: list[lad.Promo]
    todo: list[lad.Todo]
    days: list[lad.Day]
    stale: list[str]  # почему план устарел; пусто — актуален
    recommended: bool  # план — рекомендация сервиса, а не сохранённая версия
    problem: str | None  # почему лесенку не построить


def saved_choices(data: ProductData) -> list[lad.Choice]:
    # до правки 17.12 место было только у усиливающих (номер среди них), у якоря — нет: такой план — порядок по умолчанию
    full = all(st.owner_order is not None for st in data.saved_steps)
    return [lad.Choice(str(st.promotion_id), st.owner_order if full else None, st.owner_price, st.owner_days)
            for st in data.saved_steps]


def build(data: ProductData, s: lad.Settings, now: datetime, choices: list[lad.Choice] | None = None) -> Plan:
    """План товара: выбор владельца (или сохранённая версия, или рекомендация), ступени, «Что сделать», лента."""
    if data.econ is None:
        why = "Нет данных для расчёта цены: " + " ".join(data.missing or ["нет себестоимости или комиссии."])
        return Plan(data, None, [], [], [], [], [], [], True, why)
    th = lad.thresholds(data.econ, s)
    if th is None or th.target is None:
        return Plan(data, th, [], [], [], [], [], [], True,
                    "Целевая маржа недостижима: комиссии и расходы забирают слишком большую долю цены. Проверьте "
                    "целевую маржу в «Настройках → Цены».")
    recommended = choices is None and data.version is None
    planned = None
    if choices is None:
        choices = saved_choices(data) if data.version is not None else lad.recommend(
            [p for p in data.promos if data.known(p.key)], data.price, th, data.econ, s, now)
        if data.version is not None:  # сохранённый план: не сделанные ступени держат свои цены, пока они допустимы
            planned = {str(st.promotion_id): st.price for st in data.saved_steps if st.price is not None}
    steps = lad.plan(data.promos, choices, data.price, th, data.econ, s, now, data.on_hand, planned)
    # правка 17.12: порядок плана — явно, местом в цепочке (сохраняется и уходит на экран): порядок по умолчанию
    # считается от сегодняшнего дня и не должен перестраивать план, по которому уже входят в акции
    own = {c.key: c for c in choices}
    choices = [lad.Choice(st.promo.key, n, own[st.promo.key].price if st.promo.key in own else None,
                          own[st.promo.key].days if st.promo.key in own else None)
               for n, st in enumerate(steps, start=1)]
    keys = {st.promo.key for st in steps}
    outside = [p for p in data.promos if p.participating and p.key not in keys]
    todo = lad.todos(steps, outside, data.price, data.old_price, th, data.econ, s, now, data.raise_state)
    if data.limit_plan:
        todo = [t for t in todo if t.kind != lad.RAISE]
    days = lad.timeline(steps, todo, outside, data.price, th, now.astimezone(lad.MSK).date(), now)
    stale = staleness(data, steps, s, now) if data.version is not None else []
    problem = None if data.price else "Нет цены товара из Ozon — обновите товары."
    return Plan(data, th, choices, steps, outside, todo, days, stale, recommended, problem)


def plan_basis(data: ProductData, keys: list[str]) -> dict:
    by_key = {p.key: p for p in data.promos}
    return lad.basis(data.price, data.old_price, data.cost, [by_key[k] for k in keys if k in by_key])


def staleness(data: ProductData, steps: list[lad.Step], s: lad.Settings, now: datetime) -> list[str]:
    """Почему сохранённый план устарел: данные Ozon изменились, акция пропала, сохранён больше суток назад, при тех же
    данных цены ступеней теперь другие (изменились настройки или расходы)."""
    v = data.version
    keys = [str(st.promotion_id) for st in data.saved_steps]
    now_basis = plan_basis(data, keys)
    # ступень сделана (через сервис или сами в кабинете Ozon, правка 10.12.2026) — это выполнение плана, а не изменение
    # данных; Ozon сам добавил товар (автодобавление) — план устарел
    done = {st.promo.key for st in steps if st.binding == lad.BY_DONE}
    was_promos = v.basis.get("promos") or {}
    for key, cur in (now_basis.get("promos") or {}).items():
        before = was_promos.get(key)
        if before is not None and cur["participating"] and key in done:
            cur["participating"], cur["price"] = before.get("participating"), before.get("price")
    was = {**v.basis, "promos": {k: b for k, b in was_promos.items() if k in set(keys)}}
    out = lad.diff(was, now_basis)
    missing = [k for k in keys if k not in data.rows]
    for k in missing:
        title = ((v.basis.get("promos") or {}).get(k) or {}).get("title") or "акция"
        if not any(title in line for line in out):
            out.append(f"«{title}»: товара больше нет среди участников и кандидатов этой акции.")
    if settings_dict(s) != {k: _typed(k, x) for k, x in (v.settings or {}).items() if k in SETTING_FIELDS}:
        out.append("Изменились настройки лесенки.")
    now_prices = {st.promo.key: st.price for st in steps}
    for st in data.saved_steps:
        k = str(st.promotion_id)
        if k in now_prices and k not in done and st.price is not None and now_prices[k] is not None \
                and now_prices[k] != st.price:
            title = data.rows[k][0].title if k in data.rows else k
            line = f"«{title}»: цена ступени была {lad.rub(st.price)}, теперь {lad.rub(now_prices[k])}."
            if line not in out:
                out.append(line)
    if now - utc(v.created_at) > PLAN_TTL:
        out.append(f"План сохранён {utc(v.created_at).astimezone(lad.MSK):%d.%m %H:%M} — больше суток назад.")
    return out


# ── сохранить и закрыть ──
async def save(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID, choices: list[lad.Choice],
               note: str | None = None) -> Plan:
    """Новая версия плана (первая — вместе с лесенкой). Ступени «нельзя» сохраняются как есть — с пометкой."""
    ctx = await load(db, user_id, [product_id])
    data = ctx.products.get(product_id)
    if data is None or data.product.user_id != user_id:
        raise LadderError(404, "Товар не найден")
    if not choices:
        raise LadderError(400, "Выберите хотя бы одну акцию — без ступеней лесенки нет.")
    unknown = [c.key for c in choices if c.key not in data.rows]
    if unknown:
        raise LadderError(400, "Среди выбранных — акция, где товара нет среди участников и кандидатов. Обновите акции.")
    if len({c.key for c in choices}) != len(choices):
        raise LadderError(400, "Акция выбрана дважды.")
    plan = build(data, ctx.settings, ctx.now, choices)
    if plan.problem and plan.th is None:
        raise LadderError(400, plan.problem)
    now = ctx.now
    ladder = data.ladder
    if ladder is None:
        ladder = PromoLadder(id=uuid.uuid4(), user_id=user_id, product_id=product_id, created_at=now)
        db.add(ladder)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise LadderError(409, "У товара уже есть открытая лесенка — обновите страницу.") from exc
        reason, no = CREATED, 1
    else:
        same = [(c.key, c.order, c.price) for c in plan.choices] == [(c.key, c.order, c.price)
                                                                   for c in saved_choices(data)]
        reason = RECALCULATED if same else EDITED
        no = data.last_no + 1
    version = PromoLadderVersion(
        id=uuid.uuid4(), ladder_id=ladder.id, no=no, created_at=now, reason=reason,
        settings={k: str(v) for k, v in settings_dict(ctx.settings).items()},
        basis=plan_basis(data, [c.key for c in plan.choices]), note=(note or "").strip() or None,
    )
    db.add(version)
    await db.flush()  # версия — раньше ступеней: в Postgres внешний ключ ступени проверяется сразу (в SQLite тестов — нет)
    order = {c.key: c.order for c in plan.choices}  # правка 17.12: место каждой ступени — явно
    for st in plan.steps:
        db.add(PromoLadderStep(
            id=uuid.uuid4(), version_id=version.id, promotion_id=uuid.UUID(st.promo.key), group_no=st.group,
            position=st.position, role=st.role, owner_order=order.get(st.promo.key), owner_days=st.days,
            auto_price=st.auto_price,
            owner_price=st.owner_price, price=st.price, binding=st.binding, status=st.status, margin=st.margin,
            profit=st.profit, max_price=st.promo.max_price,
        ))
    await db.commit()
    return await product_plan(db, user_id, product_id)


async def close(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID, note: str | None = None) -> Plan:
    ladder = await db.scalar(select(PromoLadder).where(
        PromoLadder.user_id == user_id, PromoLadder.product_id == product_id, PromoLadder.closed_at.is_(None)))
    if ladder is None:
        raise LadderError(404, "У товара нет открытой лесенки.")
    ladder.closed_at, ladder.close_note = _now(), (note or "").strip() or None
    await db.commit()
    return await product_plan(db, user_id, product_id)


async def product_plan(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID,
                       choices: list[lad.Choice] | None = None, now: datetime | None = None) -> Plan:
    product = await db.get(Product, product_id)
    if product is None or product.user_id != user_id:
        raise LadderError(404, "Товар не найден")
    ctx = await load(db, user_id, [product_id], now)
    return build(ctx.products[product_id], ctx.settings, ctx.now, choices)


async def history(db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID, limit: int = 20) -> dict:
    """Версии плана всех лесенок товара и последние отправки — новые первыми."""
    ladders = (await db.execute(select(PromoLadder).where(
        PromoLadder.user_id == user_id, PromoLadder.product_id == product_id))).scalars().all()
    versions = (await db.execute(select(PromoLadderVersion).where(
        PromoLadderVersion.ladder_id.in_([lr.id for lr in ladders])).order_by(PromoLadderVersion.created_at.desc())
        .limit(limit))).scalars().all() if ladders else []
    acts = (await db.execute(select(PromoLadderAction).where(
        PromoLadderAction.user_id == user_id, PromoLadderAction.product_id == product_id,
        PromoLadderAction.status.notin_((PREVIEW, BLOCKED)),
    ).order_by(PromoLadderAction.created_at.desc()).limit(limit))).scalars().all()
    return {"ladders": ladders, "versions": versions, "actions": acts}


# ── список товаров ──
def summary(plan: Plan, now: datetime) -> dict:
    data = plan.data
    ready = [t for t in plan.todo if t.ready(now)]
    usable = [st for st in plan.steps if st.usable]
    raise_todo = next((t for t in plan.todo if t.kind == lad.RAISE), None)
    return {
        "product": data.product, "price": data.price, "has_ladder": data.version is not None,
        "version_no": data.version.no if data.version else None,
        "saved_at": utc(data.version.created_at) if data.version else None,
        "steps": len(usable), "promos": len(data.promos), "ready": len(ready),
        "urgent": sum(t.urgent for t in ready), "next": (plan.todo[0] if plan.todo else None),
        "stale": bool(plan.stale), "raising": raise_todo is not None,
        "can_start": data.version is None and plan.th is not None and bool(usable),
        "target": plan.th.target if plan.th else None, "anchor": plan.th.anchor if plan.th else None,
        "floor": plan.th.floor if plan.th else None, "problem": plan.problem,
    }


def in_tab(row: dict, tab: str) -> bool:
    return {
        "due": row["ready"] > 0 and (row["has_ladder"] or row["raising"]),
        "active": row["has_ladder"], "can_start": row["can_start"], "stale": row["stale"],
        "raise": row["raising"], "all": True,
    }[tab]


async def overview(db: AsyncSession, user_id: uuid.UUID, tab: str = "all", search: str | None = None,
                   now: datetime | None = None) -> dict:
    ctx = await load(db, user_id, now=now)
    rows = [summary(build(d, ctx.settings, ctx.now), ctx.now) for d in ctx.products.values()]
    rows = [r for r in rows if r["has_ladder"] or r["promos"] or r["raising"]]
    all_rows = len(rows)
    if search:
        q = search.strip().lower()
        rows = [r for r in rows if q in (r["product"].offer_id or "").lower() or q in (r["product"].name or "").lower()
                or q == str(r["product"].ozon_sku or "")]
    counts = {t: sum(in_tab(r, t) for r in rows) for t in TABS}
    shown = [r for r in rows if in_tab(r, tab)]
    shown.sort(key=lambda r: (-r["urgent"], -r["ready"], not r["has_ladder"], (r["product"].name or "").lower()))
    return {"tab": tab, "counts": counts, "items": shown, "settings": ctx.settings,
            "common_count": sum(bool(d.shared) for d in ctx.products.values()), "own_count": all_rows}


def early_warning(plan: Plan, todo: lad.Todo, now: datetime) -> str:
    """Вход раньше дня ступени: покупатель сразу увидит её цену, ступени дороже не успеют продержаться."""
    today = now.astimezone(lad.MSK).date()
    own = next((st for st in plan.steps if st.promo.key == todo.key), None)
    start = own.promo.start.astimezone(lad.MSK).date() if own and own.promo.start else today
    early = max(today, start)  # с этого дня покупатель увидит цену, если войти сейчас
    # ступени дороже, которые стоят в очереди раньше и чьи дни ранний вход перекроет (не следующий цикл)
    skipped = [st for st in plan.steps if st.usable and st.price is not None and todo.price is not None
               and st.price > todo.price and st.promo.key != todo.key
               and st.enter_day is not None and todo.enter_day is not None and st.enter_day < todo.enter_day
               and st.hold_until is not None and st.hold_until > early]
    join = todo.kind == lad.JOIN
    text = (f"Рано: по лесенке {'входить' if join else 'менять цену'} с {todo.enter_from.astimezone(lad.MSK):%d.%m}. "
            f"Если {'войти' if join else 'изменить'} сейчас, покупатель увидит {lad.rub(todo.price)} уже с {early:%d.%m}")
    if skipped:
        text += (", и ступени дороже (" + ", ".join(f"«{st.promo.title}» {lad.rub(st.price)}" for st in skipped)
                 + ") не успеют продержаться")
    return text + "."


# ── отправка ──
COMMON_PRICE = ("Не отправляем: в «Эластичном» и «Максимальном бустинге» у товара одна предельная цена на все акции — эта "
                "ступень изменила бы её везде. Меняйте цену товара в «Ценах».")


@dataclass(frozen=True)
class Item:
    product_id: uuid.UUID
    kind: str
    promotion_id: uuid.UUID | None = None


async def _ozon_state(client: OzonClient, db: AsyncSession, data: ProductData, promo: Promotion | None) -> dict:
    """Свежие данные из Ozon для сверки: цена и зачёркнутая товара, состояние акции и товара в ней."""
    fresh = (await price_updater.fresh_prices(db, client, [data.product]))[data.product.id]
    out: dict = {"price": _s(positive(fresh.price) if fresh else None),
                 "old_price": _s(positive(fresh.old_price) if fresh else None)}
    if promo is None:
        return out
    actions = await psync.fetch_actions(client)
    a = next((x for x in actions if psync.to_id(x.get("id")) == promo.ozon_action_id), None)
    if a is None:
        out["promo"] = None
        return out
    pid = data.product.ozon_product_id
    state = {"end": _t(psync.parse_dt(a.get("date_end"))), "freeze": _t(psync.parse_dt(a.get("freeze_date"))),
             "participating": False, "price": None, "max_price": None}
    for path, active in ((psync.PRODUCTS_PATH, True), (psync.CANDIDATES_PATH, False)):
        items = await psync.fetch_action_products(client, path, promo.ozon_action_id)
        it = next((x for x in items if psync.to_id(x.get("id") or x.get("product_id")) == pid), None)
        if it is not None:
            state.update(participating=active, price=_s(positive(psync.money(it.get("action_price"))) if active
                                                       else None),
                         max_price=_s(positive(psync.money(it.get("max_action_price")))))
            break
    out["promo"] = state
    return out


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(Decimal(v).quantize(CENT))


def _t(v: datetime | None) -> str | None:
    return v.astimezone(UTC).isoformat() if v is not None else None


def _db_state(data: ProductData, promo_key: str | None) -> dict:
    """То же, что _ozon_state, — по данным сервиса."""
    out: dict = {"price": _s(data.price), "old_price": _s(data.old_price)}
    if promo_key is None:
        return out
    p = next((x for x in data.promos if x.key == promo_key), None)
    if p is None:
        out["promo"] = None
        return out
    out["promo"] = {"end": _t(p.end), "freeze": _t(p.freeze), "participating": p.participating,
                    "price": _s(p.current_price), "max_price": _s(p.max_price)}
    return out


_STATE_NAMES = {"price": "цена в акции", "max_price": "цена входа", "participating": "участие", "end": "конец акции",
                "freeze": "заморозка"}


def state_diff(was: dict, now: dict) -> list[str]:
    out = []
    for key, name in (("price", "Цена без скидок"), ("old_price", "Зачёркнутая цена")):
        if was.get(key) != now.get(key):
            out.append(f"{name}: в сервисе {lad._val(was.get(key))}, в Ozon {lad._val(now.get(key))}.")
    if "promo" in was or "promo" in now:
        a, b = was.get("promo"), now.get("promo")
        if a is not None and b is None:
            out.append("Акции больше нет в Ozon.")
        elif a is not None and b is not None:
            for key, name in _STATE_NAMES.items():
                if a.get(key) != b.get(key):
                    out.append(f"Акция, {name}: в сервисе {lad._val(a.get(key))}, в Ozon {lad._val(b.get(key))}.")
    return out


async def preview_actions(db: AsyncSession, user_id: uuid.UUID, items: list[Item]) -> dict:
    """Предпросмотр списка действий: в Ozon ничего не меняется. Живёт 15 минут."""
    if not items:
        raise LadderError(400, "Не выбрано ни одного действия.")
    if len(items) > MAX_ITEMS:
        raise LadderError(400, f"За раз — не больше {MAX_ITEMS} действий.")
    if len(set(items)) != len(items):
        raise LadderError(400, "Одно и то же действие выбрано дважды.")
    owned = set((await db.execute(select(Product.id).where(
        Product.user_id == user_id, Product.id.in_({i.product_id for i in items})))).scalars())
    if any(i.product_id not in owned for i in items):
        raise LadderError(404, "Товар не найден")
    now = _now()
    batch_id = uuid.uuid4()
    rows: list[PromoLadderAction] = []
    try:
        async with await get_ozon_client(user_id, db) as client:
            for no, item in enumerate(items, start=1):
                rows.append(await _preview_one(db, client, user_id, item, batch_id, no, now))
    except OzonNotConfiguredError as exc:
        await db.rollback()
        raise LadderError(400, exc.message) from exc
    await db.commit()
    ok = [r for r in rows if r.status == PREVIEW]
    return {"batch_id": batch_id, "created_at": now, "expires_at": now + PREVIEW_TTL, "items": rows,
            "applicable": len(ok), "confirmation": price_safety.required_confirmation(len(ok))}


async def _preview_one(db: AsyncSession, client: OzonClient, user_id: uuid.UUID, item: Item, batch_id: uuid.UUID,
                       no: int, now: datetime) -> PromoLadderAction:
    product = await db.get(Product, item.product_id)
    if product is None or product.user_id != user_id:
        raise LadderError(404, "Товар не найден")
    ctx = await load(db, user_id, [product.id], now)
    data = ctx.products[product.id]
    plan = build(data, ctx.settings, now)
    key = str(item.promotion_id) if item.promotion_id else None
    todo = next((t for t in plan.todo if t.kind == item.kind and t.key == key), None)
    row = PromoLadderAction(
        id=uuid.uuid4(), user_id=user_id, product_id=product.id, ladder_id=data.ladder.id if data.ladder else None,
        version_id=data.version.id if data.version else None, batch_id=batch_id, batch_no=no, kind=item.kind,
        promotion_id=item.promotion_id if key in data.rows else None, created_at=now, expires_at=now + PREVIEW_TTL,
        status=PREVIEW, title=todo.title if todo else KIND_TITLES.get(item.kind, item.kind),
        price=todo.price if todo else None, old_price=todo.old_price if todo else None,
        current=todo.current if todo else None,
    )
    db.add(row)
    errors: list[str] = []
    warnings: list[str] = []

    def block(*texts: str) -> PromoLadderAction:
        row.status, row.errors, row.warnings = BLOCKED, [*errors, *texts], warnings or None
        return row

    if todo is not None and todo.locked:
        return block(COMMON_PRICE)
    if todo is None or not todo.sendable:
        return block("Этого действия сейчас нет в «Что сделать» — обновите страницу: данные могли измениться.")
    if todo.due_at is not None and todo.due_at > now:
        return block(f"Следующий шаг подъёма — не раньше {todo.due_at.astimezone(lad.MSK):%d.%m %H:%M}.")
    if todo.enter_from is not None and todo.enter_from > now:  # раньше очереди — можно, но лесенка сократится
        warnings.append(early_warning(plan, todo, now))
    in_plan = key is not None and any(st.promo.key == key for st in plan.steps)
    if in_plan and data.version is None:
        return block("Сначала сохраните план лесенки — ступени отправляются по сохранённому плану.")
    if in_plan and plan.stale:
        return block("План устарел — пересчитайте и сохраните его: " + " ".join(plan.stale))

    promo = data.rows[key][0] if key in data.rows else None
    try:
        fresh = await _ozon_state(client, db, data, promo)
    except OzonAuthError as exc:
        return block(f"{exc.message}. Проверьте права API-ключа.")
    except OzonAPIError as exc:
        return block(f"Не удалось проверить данные в Ozon: {exc.message}. Попробуйте через минуту.")
    row.fresh = fresh
    changes = state_diff(_db_state(data, key), fresh)
    if changes:
        return block("В Ozon данные не такие, как в сервисе, — обновите акции и цены, затем пересчитайте план: "
                     + " ".join(changes))

    if item.kind in (lad.JOIN, lad.UPDATE, lad.LEAVE):
        try:
            target = await pa.load_target(db, user_id, item.promotion_id, product.id)
        except pa.ActionError as exc:
            return block(exc.message)
        pv = (await pa.leave_preview(db, user_id, target) if item.kind == lad.LEAVE
              else await pa.join_preview(db, user_id, target, todo.price, None))
        errors += pv["errors"]
        warnings += pv["warnings"]
        if pv.get("needs_loss_ack"):
            errors.append("По этой цене каждая продажа в минус — лесенка такое не отправляет.")
    elif item.kind == lad.RAISE:
        step = f"шаг {todo.step_no} из {todo.steps_total}" if todo.step_no else "шаг"
        try:
            pv = await price_updater.preview(db, user_id, product, todo.price,
                                             f"Лесенка акций: защитный подъём, {step}", new_old_price=todo.old_price)
        except price_updater.PriceUpdateError as exc:
            return block(exc.message)
        row.price_change_id = pv["preview_id"]
        errors += pv["errors"]
        warnings += pv["warnings"]
    row.status = BLOCKED if errors else PREVIEW
    row.errors, row.warnings = errors or None, warnings or None
    return row


# ── «Уже сделал в Ozon» (правка 10.12.2026) ──
def done_in_ozon(todo: lad.Todo, title: str, fresh: dict) -> tuple[bool, str]:
    """Сделано ли действие по свежим данным Ozon. Второе — понятный текст: что в Ozon сейчас."""
    promo = fresh.get("promo")
    inside = bool(promo and promo.get("participating"))
    now_price = Decimal(promo["price"]) if inside and promo.get("price") else None
    base = Decimal(fresh["price"]) if fresh.get("price") else None
    if todo.kind == lad.JOIN:
        if inside:
            return True, f"Ozon показывает товар в акции «{title}»" + (f" по {lad.rub(now_price)}." if now_price else ".")
        return False, f"Ozon пока не показывает товар в акции «{title}». Проверьте в кабинете или нажмите позже."
    if todo.kind == lad.UPDATE:
        if not inside:
            return False, f"Ozon не показывает товар в акции «{title}»."
        if now_price is not None and todo.price is not None and now_price == todo.price:
            return True, f"В акции «{title}» в Ozon — {lad.rub(now_price)}, как по плану."
        return False, (f"В акции «{title}» в Ozon — {lad.rub(now_price)}, по плану — {lad.rub(todo.price)}. "
                       "Если так и задумано — впишите эту цену своей ценой ступени и сохраните план.")
    if todo.kind == lad.LEAVE:
        if not inside:
            return True, f"Ozon больше не показывает товар в акции «{title}»."
        return False, f"Товар всё ещё в акции «{title}» — Ozon пока не показывает выход."
    if todo.kind == lad.RAISE:
        if base is not None and todo.price is not None and base >= todo.price:
            return True, f"Цена без скидок в Ozon — {lad.rub(base)}."
        return False, f"Цена без скидок в Ozon — {lad.rub(base)}, шаг — до {lad.rub(todo.price)}."
    return False, "Это действие отметить нельзя."


async def mark_done(db: AsyncSession, user_id: uuid.UUID, item: Item) -> dict:
    """Владелец сделал действие сам в кабинете Ozon: сверяем со свежими данными Ozon. Сделано — запись в журнале
    лесенки (статус «сделано в кабинете»), дальше — загрузка акций или цен, чтобы сервис увидел это у себя.
    В Ozon ничего не отправляется."""
    product = await db.get(Product, item.product_id)
    if product is None or product.user_id != user_id:
        raise LadderError(404, "Товар не найден")
    now = _now()
    ctx = await load(db, user_id, [product.id], now)
    data = ctx.products[product.id]
    plan = build(data, ctx.settings, now)
    key = str(item.promotion_id) if item.promotion_id else None
    todo = next((t for t in plan.todo if t.kind == item.kind and t.key == key), None)
    if todo is None or not todo.sendable:
        raise LadderError(409, "Этого действия уже нет в «Что сделать» — обновите страницу.")
    promo = data.rows[key][0] if key in data.rows else None
    try:
        async with await get_ozon_client(user_id, db) as client:
            fresh = await _ozon_state(client, db, data, promo)
    except OzonNotConfiguredError as exc:
        raise LadderError(400, exc.message) from exc
    except OzonAuthError as exc:
        raise LadderError(400, f"{exc.message}. Проверьте права API-ключа.") from exc
    except OzonAPIError as exc:
        raise LadderError(502, f"Не удалось проверить данные в Ozon: {exc.message}. Попробуйте через минуту.") from exc
    done, message = done_in_ozon(todo, promo.title if promo else "", fresh)
    if not done:
        return {"done": False, "message": message, "sync": []}
    batch_id = uuid.uuid4()
    db.add(PromoLadderAction(
        id=uuid.uuid4(), user_id=user_id, product_id=product.id, ladder_id=data.ladder.id if data.ladder else None,
        version_id=data.version.id if data.version else None, batch_id=batch_id, batch_no=1, kind=item.kind,
        promotion_id=item.promotion_id if key in data.rows else None, created_at=now, expires_at=now,
        status=OUTSIDE, title=todo.title, price=todo.price, old_price=todo.old_price, current=todo.current,
        # как у отправки: состояние до шага (для подъёма — начало цепочки), и что Ozon показал при проверке
        fresh={**_db_state(data, key), "ozon": fresh}, message=f"Сделано в кабинете Ozon. {message}",
        finished_at=now,
    ))
    await db.commit()
    return {"done": True, "message": message, "sync": ["products"] if item.kind == lad.RAISE else ["promotions"]}


async def apply_actions(db: AsyncSession, user_id: uuid.UUID, batch_id: uuid.UUID, *, confirmed: bool = False,
                        confirm_word: str | None = None, request: Request | None = None) -> dict:
    """Отправить предпросмотр списка — один раз. Итог — по каждому действию."""
    rows = (await db.execute(select(PromoLadderAction).where(
        PromoLadderAction.user_id == user_id, PromoLadderAction.batch_id == batch_id,
    ).order_by(PromoLadderAction.batch_no))).scalars().all()
    if not rows:
        raise LadderError(404, "Предпросмотр не найден — рассчитайте действия заново.")
    ready = [r for r in rows if r.status == PREVIEW]
    if not ready:
        raise LadderError(409, "Этот список уже отправляли или в нём нечего отправить — рассчитайте действия заново.")
    now = _now()
    if any(now > utc(r.expires_at) for r in ready):
        raise LadderError(410, "Предпросмотр устарел (действует 15 минут) — рассчитайте действия заново: данные в "
                               "Ozon могли измениться.")
    need = price_safety.required_confirmation(len(ready))
    if need == price_safety.CONFIRM and not confirmed:
        raise LadderError(400, f"Действий больше {price_safety.CONFIRM_ABOVE} — подтвердите, что проверили список.")
    if need == price_safety.WORD and (confirm_word or "").strip().upper() != price_safety.CONFIRM_WORD:
        raise LadderError(400, f"Действий больше {price_safety.CONFIRM_WORD_ABOVE} — введите слово "
                               f"«{price_safety.CONFIRM_WORD}».")
    failed: set[uuid.UUID] = set()
    for r in ready:
        claimed = await db.execute(update(PromoLadderAction).where(
            PromoLadderAction.id == r.id, PromoLadderAction.status == PREVIEW).values(status=SENDING))
        await db.commit()
        if claimed.rowcount != 1:
            continue  # уже отправляет другой запрос
        await db.refresh(r)
        if r.product_id in failed:
            _finish(r, SKIPPED, "Не отправлено: предыдущее действие этого товара не прошло.")
            await db.commit()
            continue
        status, message = await _send(db, user_id, r, request)
        _finish(r, status, message)
        if status != APPLIED:
            failed.add(r.product_id)
        await db.commit()
    rows = (await db.execute(select(PromoLadderAction).where(PromoLadderAction.batch_id == batch_id)
                             .order_by(PromoLadderAction.batch_no))).scalars().all()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    return {"batch_id": batch_id, "items": rows, "counts": counts}


def _finish(r: PromoLadderAction, status: str, message: str | None) -> None:
    r.status, r.message, r.finished_at = status, message, _now()


_HTTP_STATUS = {504: UNKNOWN, 502: FAILED, 403: FAILED}


async def _send(db: AsyncSession, user_id: uuid.UUID, r: PromoLadderAction, request: Request | None
                ) -> tuple[str, str]:
    """Сверить Ozon с предпросмотром и отправить действие путём 4.3 или 6.2. (итог, текст)"""
    product = await db.get(Product, r.product_id)
    promo = await db.get(Promotion, r.promotion_id) if r.promotion_id else None
    if promo is not None and is_common_price(promo.title, promo.action_type):
        return REJECTED, COMMON_PRICE  # предпросмотр сделан до 9.2b
    ctx = await load(db, user_id, [product.id])
    data = ctx.products[product.id]
    try:
        async with await get_ozon_client(user_id, db) as client:
            fresh = await _ozon_state(client, db, data, promo)
    except OzonAPIError as exc:
        return FAILED, f"Не удалось проверить данные в Ozon перед отправкой: {exc.message}. Ничего не отправили."
    changes = state_diff(r.fresh or {}, fresh)
    if changes:
        return STALE, "В Ozon изменилось после предпросмотра — не отправили: " + " ".join(changes)
    try:
        if r.kind in (lad.JOIN, lad.UPDATE):
            target = await pa.load_target(db, user_id, r.promotion_id, product.id)
            res = await pa.apply_join(db, user_id, target, r.price, None, False, request)
        elif r.kind == lad.LEAVE:
            target = await pa.load_target(db, user_id, r.promotion_id, product.id)
            res = await pa.apply_leave(db, user_id, target, request)
        elif r.kind == lad.RAISE and r.price_change_id is not None:
            res = await price_updater.apply(db, user_id, r.price_change_id, request)
        else:
            return REJECTED, "Неизвестное действие — ничего не отправили."
    except (pa.ActionError, price_updater.PriceUpdateError) as exc:  # попытка и отказ уже в журнале (4.3 / 6.2)
        return _HTTP_STATUS.get(exc.status_code, REJECTED), exc.message
    return APPLIED, res.get("message") or "Отправлено в Ozon."

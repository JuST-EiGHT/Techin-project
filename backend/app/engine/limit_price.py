"""Общая предельная цена товара в акциях Ozon (шаг 9.2b, `docs/prompts/9.2b_limit_price.md`). Без БД и HTTP.

Справка Ozon (текст прислал владелец 24.12.2026): «Эластичный бустинг» и «Скидка на сток» («Максимальный бустинг»,
«усиление») управляются предельной ценой товара — одной на все такие акции. Цена не выше порога акции — товар участвует,
выше — выходит; количество ограничить нельзя. У остальных акций (распродажа стока, промокоды, дополнительная скидка) —
свои условия, здесь их не считаем.

Этап 2 — уровни цены и план по дням (решения владельца 24.12.2026): рекомендуем самую высокую цену, при которой товар
остаётся в акции с наибольшим бустингом; план идёт ступенями по порогам сверху вниз, после последней — подъём и новый
цикл. Цены — только пороги акций, не процент от текущей цены: от неё Ozon снижал бы цену по кругу.
"""
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from functools import cached_property

from app.engine.promo_ladder import (
    CENT,
    HUNDRED,
    MAX_DAYS,
    MSK,
    Econ,
    Promo,
    Thresholds,
    day_text,
    rub,
)
from app.engine.promotions import is_boosting, is_whole_stock


def is_common_price(title: str | None, action_type: str | None) -> bool:
    """Акция управляется общей предельной ценой товара."""
    return is_whole_stock(title, action_type) or is_boosting(title, action_type)


COMMON, PERCENT, OWN = "common", "percent", "own"


def own_known(title: str | None, action_type: str | None) -> bool:
    """Точно знаем, что цена в акции своя. Остальные типы — «тип не определён»: показываем, но не рекомендуем."""
    return "STOCK_SALE" in (action_type or "").upper() or "распродажа стока" in (title or "").lower()


def is_elastic(title: str | None, action_type: str | None) -> bool:
    return "эластичн" in (title or "").lower() or "ELASTIC" in (action_type or "").upper()


def price_kind(title: str | None, action_type: str | None, voucher: bool = False) -> str:
    """Чем задаётся цена в акции (новость Ozon 08.10.2026): common — предельной ценой товара; percent — скидкой от неё
    («Дополнительная скидка», промокоды): своей цены нет, решают только, входить ли; own — своей («Распродажа стока»)."""
    if is_common_price(title, action_type):
        return COMMON
    t = (title or "").lower().replace("ё", "е")
    return PERCENT if voucher or "промокод" in t or "дополнительная скидка" in t else OWN


@dataclass(frozen=True)
class Offer:
    """Товар в акции с общей ценой: участник или кандидат (по последней загрузке акций)."""

    key: str
    title: str
    threshold: Decimal | None  # порог: максимальная цена для участия; None — Ozon не сообщил
    participating: bool
    start: datetime | None = None
    end: datetime | None = None
    freeze: datetime | None = None
    # бустинг, %: у «Скидки на сток» — один (boost), у «Эластичного» — от boost_min на пороге до boost_max при цене
    # price_max_boost и ниже; None — Ozon не сообщил
    boost: Decimal | None = None
    boost_min: Decimal | None = None
    boost_max: Decimal | None = None
    price_max_boost: Decimal | None = None

    @cached_property
    def span(self) -> tuple[date, date]:
        """Первый и последний день акции по Москве; конец ровно в 00:00 — накануне (как в лесенке)."""
        return Promo(self.key, self.title, self.start, self.end).span()

    @cached_property
    def freeze_day(self) -> date | None:
        return self.freeze.astimezone(MSK).date() if self.freeze is not None else None

    def active_on(self, d: date) -> bool:
        return self.span[0] <= d <= self.span[1]

    def frozen_on(self, d: date) -> bool:
        return self.freeze_day is not None and self.freeze_day <= d

    def boost_at(self, price: Decimal) -> tuple[Decimal | None, Decimal | None]:
        """Бустинг при цене: (точно будет, может быть). Между крайними ценами «Эластичного» точный процент знает только
        Ozon — гарантируем меньший."""
        if self.threshold is None or price > self.threshold:
            return None, None
        if self.boost_min is None and self.boost_max is None:
            return self.boost, self.boost
        low = self.boost_min if self.boost_min is not None else self.boost
        if self.price_max_boost is not None and price <= self.price_max_boost:
            return self.boost_max, self.boost_max
        return low, low if price == self.threshold else self.boost_max


@dataclass(frozen=True)
class Effect:
    joins: list[Offer]  # войдёт: порог не ниже новой цены, а прежняя была выше
    leaves: list[Offer]  # выйдет: новая цена выше порога
    frozen: list[Offer]  # участвует, акция заморожена, а цену поднимают
    unknown: list[Offer]  # участвует, порога Ozon не сообщил


def effect(offers: Iterable[Offer], before: Decimal | None, after: Decimal, now: datetime) -> Effect:
    """Что станет с участием, если предельная цена товара изменится с before на after."""
    out = Effect([], [], [], [])
    if before == after:
        return out
    for o in offers:
        if o.end is not None and o.end <= now:
            continue
        if o.participating:
            if o.freeze is not None and o.freeze <= now and before is not None and after > before:
                out.frozen.append(o)
            elif o.threshold is None:
                out.unknown.append(o)
            elif after > o.threshold:
                out.leaves.append(o)
        elif o.threshold is not None and after <= o.threshold and (before is None or before > o.threshold):
            out.joins.append(o)
    return out


def _names(items: list[Offer], now: datetime) -> str:
    return ", ".join(
        f"«{o.title}»" + (f" (порог {rub(o.threshold)}" + (f", с {day_text(o.start)}" if o.start and o.start > now else "")
                          + ")" if o.threshold is not None else "")
        for o in items)


def texts(e: Effect, now: datetime) -> list[str]:
    """Предупреждения для предпросмотра. Пусто — участие в акциях с общей ценой не меняется."""
    out = []
    if e.joins:
        out.append(f"По этой цене товар войдёт в акции: {_names(e.joins, now)}. Количество в них не ограничить: по этой "
                   "цене может уйти весь остаток.")
    if e.leaves:
        out.append(f"По этой цене товар выйдет из акций: {_names(e.leaves, now)}.")
    if e.frozen:
        out.append(f"Акции заморожены, повышать в них цену Ozon не даёт: {_names(e.frozen, now)}.")
    if e.unknown:
        out.append(f"Ozon не сообщил порог, проверьте участие после изменения: {_names(e.unknown, now)}.")
    return out


def entry_text(price: Decimal, before: Decimal | None) -> str:
    """Предупреждение при входе в акцию с общей ценой или изменении цены в ней."""
    was = f" вместо {rub(before)}" if before is not None else ""
    return (f"В этой акции своей цены нет: {rub(price)} станет предельной ценой товара{was} и будет действовать во всех "
            "бустингах. После конца акции цена сама не поднимется.")


def restriction_text(price: Decimal, restriction: Decimal | None) -> str | None:
    """«Ограничение для акций» Ozon опускает вслед за предельной ценой."""
    if restriction is None or restriction <= price:
        return None
    return f"Ограничение для акций в Ozon опустится с {rub(restriction)} до {rub(price)} вместе с ценой."


# --- этап 2: уровни цены -------------------------------------------------------------------------------------------

OK, BELOW_TARGET, BELOW_FLOOR, UNKNOWN = "ok", "below_target", "below_floor", "unknown"
USABLE = (OK, BELOW_TARGET)
MAX_RAISE_PCT = Decimal(20)  # за раз цену не поднимаем больше (§8, price_safety.MAX_CHANGE_PCT)


@dataclass(frozen=True)
class Level:
    """Что будет при этой предельной цене: где товар, какой бустинг, сколько останется с продажи."""

    price: Decimal
    inside: list[Offer]
    boost: Decimal | None  # наибольший из бустингов акций: складывает ли их Ozon, он не сообщает
    boost_to: Decimal | None  # может быть больше: «Эластичный» между крайними ценами
    margin: Decimal | None
    profit: Decimal | None
    status: str  # unknown — нет себестоимости или расходов: маржу не посчитать, цену не предлагаем
    recommended: bool = False


def level_at(price: Decimal, offers: Iterable[Offer], day: date, econ: Econ | None, th: Thresholds | None,
             extra_pct: Decimal = Decimal(0)) -> Level:
    """Любая цена — «а если поставить …». extra_pct — скидка сверху предельной цены («Дополнительная скидка»,
    промокод): маржа и граница — по цене уже с ней."""
    inside = [o for o in offers if o.active_on(day) and o.threshold is not None and price <= o.threshold]
    boosts = [o.boost_at(price) for o in inside]
    low = max((b for b, _ in boosts if b is not None), default=None)
    high = max((b for _, b in boosts if b is not None), default=None)
    if econ is None or th is None:
        return Level(price, inside, low, high, None, None, UNKNOWN)
    paid = (price * (1 - extra_pct / HUNDRED)).quantize(CENT, ROUND_FLOOR)
    if paid < th.floor:
        status = BELOW_FLOOR
    else:
        status = OK if th.target is not None and paid >= th.target else BELOW_TARGET
    return Level(price, inside, low, high, econ.margin(paid), econ.profit(paid), status)


def levels(offers: Iterable[Offer], day: date, econ: Econ | None, th: Thresholds | None,
           extra_pct: Decimal = Decimal(0)) -> list[Level]:
    """Уровни на день: пороги идущих акций сверху вниз; рекомендованный — самая высокая цена с наибольшим бустингом.
    Бустинг не известен ни у одной акции — рекомендуем самый высокий порог."""
    offers = list(offers)
    prices = sorted({o.threshold for o in offers if o.threshold is not None and o.active_on(day)}, reverse=True)
    out = [level_at(p, offers, day, econ, th, extra_pct) for p in prices]
    usable = [x for x in out if x.status in USABLE]
    if not usable:
        return out
    best = max(usable, key=lambda x: (x.boost if x.boost is not None else Decimal(-1), x.price))
    return [replace(x, recommended=x is best) for x in out]


# --- этап 2: план по дням -------------------------------------------------------------------------------------------

RAISE, LOWER, KEEP = "raise", "lower", "keep"
END_LEVELS, END_FLOOR, END_PROMOS = "levels", "floor", "promos"


@dataclass
class PriceStep:
    """Ступень плана: одна цена товара с … по …"""

    level: Level
    enter: date
    exit: date | None  # последний день; None — до конца горизонта ничего не меняется
    kind: str  # raise | lower | keep — что сделать с ценой в день входа
    joins: list[str] = field(default_factory=list)  # ключи акций: вошёл
    leaves: list[str] = field(default_factory=list)  # вышел
    path: list[Decimal] = field(default_factory=list)  # подъём больше 20 % — по одной цене в день
    changes: list[tuple[date, str, bool]] = field(default_factory=list)  # внутри ступени: день, акция, вошёл / вышел

    @property
    def price(self) -> Decimal:
        return self.level.price


@dataclass
class PricePlan:
    steps: list[PriceStep]
    end: str | None  # чем кончился цикл: levels — прошли все пороги, floor — дальше ниже границы, promos — акций нет
    next: PriceStep | None = None  # первая ступень нового цикла
    raise_blocked: list[str] = field(default_factory=list)  # замороженные акции, из-за которых подъём отложен
    idle_price: Decimal | None = None  # акции кончились: цена до следующих — не ниже целевой с запасом


def next_price(price: Decimal | None, goal: Decimal) -> Decimal:
    """Какую цену ставить сейчас, чтобы дойти до goal: за раз — не больше 20 % в любую сторону (§8)."""
    if price is None or price <= 0:
        return goal
    up = (price * (1 + MAX_RAISE_PCT / HUNDRED)).quantize(CENT, ROUND_FLOOR)
    down = (price * (1 - MAX_RAISE_PCT / HUNDRED)).quantize(CENT, ROUND_CEILING)
    return min(max(goal, down), up)


def raise_path(price: Decimal, goal: Decimal) -> list[Decimal]:
    """Подъём частями: не больше 20 % за раз (§8)."""
    out: list[Decimal] = []
    while price > 0 and (step := next_price(price, goal)) != goal and step > price:
        out.append(price := step)
    return [*out, goal]


class _Days:
    """Акции товара по дням: где товар при цене, какие уровни годятся, что держит подъём."""

    def __init__(self, offers: Iterable[Offer], now: datetime, econ: Econ | None, th: Thresholds | None,
                 extra_pct: Decimal, skip: Iterable[str] = ()):
        self.offers = [o for o in offers if o.end is None or o.end > now]
        self.today = now.astimezone(MSK).date()
        self.horizon = self.today + timedelta(days=MAX_DAYS)
        self.econ, self.th, self.extra = econ, th, extra_pct
        skip = set(skip)
        self.aims = [o for o in self.offers if o.key not in skip]
        self._usable: dict[frozenset[str], list[Decimal]] = {}

    def usable(self, d: date) -> list[Decimal]:
        """Пороги дня сверху вниз, до которых можно опускаться."""
        live = [o for o in self.aims if o.threshold is not None and o.active_on(d)]
        key = frozenset(o.key for o in live)
        if key not in self._usable:
            self._usable[key] = sorted(
                (p for p in {o.threshold for o in live} if self.level(p, d).status in USABLE), reverse=True)
        return self._usable[key]

    def level(self, price: Decimal, d: date) -> Level:
        return level_at(price, self.offers, d, self.econ, self.th, self.extra)

    def inside(self, price: Decimal | None, d: date) -> set[str]:
        return set() if price is None else {
            o.key for o in self.offers if o.threshold is not None and price <= o.threshold and o.active_on(d)}

    def frozen(self, price: Decimal | None, d: date) -> list[Offer]:
        """Акции, где товар уже участвует и цену не поднять: на сегодня — по данным Ozon, дальше — по плану."""
        keys = ({o.key for o in self.offers if o.participating and o.active_on(d)} if d == self.today
                else self.inside(price, d))
        return [o for o in self.offers if o.key in keys and o.frozen_on(d)]

    def make(self, price: Decimal, before: Decimal | None, d: date) -> PriceStep:
        kind = KEEP if before == price else RAISE if before is not None and price > before else LOWER
        was = ({o.key for o in self.offers if o.participating} if d == self.today
               else self.inside(before, d - timedelta(days=1)))
        will = self.inside(price, d)
        live = {o.key for o in self.offers if o.active_on(d)}
        return PriceStep(self.level(price, d), d, None, kind, sorted(will - was), sorted((was - will) & live),
                         raise_path(before, price) if kind == RAISE and before is not None else [])

    def start(self, d: date, price: Decimal | None, *, up: bool) -> tuple[PriceStep | None, list[str]]:
        """Первая ступень цикла не раньше дня d; up — только подъём. Заморозка — ждём её конца."""
        blocked: list[str] = []
        while d <= self.horizon:
            prices = self.usable(d)
            if prices and price is not None and prices[0] > price and (stop := self.frozen(price, d)):
                blocked += [o.title for o in stop if o.title not in blocked]
                prices = [] if up else [p for p in prices if p <= price]
            if prices and (not up or price is None or prices[0] > price):
                return self.make(prices[0], price, d), blocked
            d += timedelta(days=1)
        return None, blocked

    def changes(self, step: PriceStep) -> list[tuple[date, str, bool]]:
        """Акция началась или кончилась, пока цена стоит."""
        out, d, was = [], step.enter, self.inside(step.price, step.enter)
        while d < (step.exit or self.horizon):
            d += timedelta(days=1)
            now_in = self.inside(step.price, d)
            out += [(d, k, k in now_in) for k in sorted(was ^ now_in)]
            was = now_in
        return out


def plan(offers: Iterable[Offer], current: Decimal | None, now: datetime, econ: Econ | None, th: Thresholds | None,
         hold_days: int = 3, *, skip: Iterable[str] = (), days: dict[Decimal, int] | None = None,
         extra_pct: Decimal = Decimal(0), since: date | None = None) -> PricePlan:
    """Ступени по порогам с сегодняшнего дня: самый высокий порог → следующий → … → последний не ниже границы.

    current — предельная цена сейчас; skip — акции, ради порога которых цену не держим (товар в них всё равно участвует,
    если цена подходит); days — свой срок ступени по её цене. since — цикл уже идёт, и нынешняя цена стоит с этого дня:
    продолжаем с неё, а не с начала. Акции с порогом ступени кончились раньше срока — ступень короче. После последней
    ступени — подъём к началу нового цикла (`next`); поднимать некуда — цена держится."""
    out, days = PricePlan([], None), days or {}
    if econ is None or th is None:
        return out
    x = _Days(offers, now, econ, th, extra_pct, skip)
    step, left = None, None
    if since is not None and current is not None:
        rest = [p for p in x.usable(x.today) if p <= current]
        if rest and rest[0] == current:
            left = days.get(current, hold_days) - (x.today - since).days
            if left <= 0:
                rest, left = rest[1:], None
        if rest:
            step = x.make(rest[0], current, x.today)
    if step is None:
        step, out.raise_blocked = x.start(x.today, current, up=False)
    while step is not None:
        out.steps.append(step)
        first = step.enter + timedelta(days=max(len(step.path) - 1, 0))  # подъём частями: срок — с нужной цены
        last = first + timedelta(days=max(left or days.get(step.price, hold_days), 1) - 1)
        left = None
        d = step.enter
        while d < last and step.price in x.usable(d + timedelta(days=1)):
            d += timedelta(days=1)
        after = d + timedelta(days=1)
        if lower := [p for p in x.usable(after) if p < step.price]:
            step.exit = d
            step = x.make(lower[0], step.price, after)
            continue
        below = any(o.threshold is not None and o.threshold < step.price and o.active_on(after) for o in x.aims)
        out.next, blocked = x.start(after, step.price, up=True)
        # цена держится до подъёма, но не дольше акций, в которых с ней товар
        while d < x.horizon and x.inside(step.price, d + timedelta(days=1)) and (
                out.next is None or d + timedelta(days=1) < out.next.enter):
            d += timedelta(days=1)
        step.exit = None if d >= x.horizon else d
        out.end = END_FLOOR if below else END_LEVELS
        if d < x.horizon and (out.next is None or d + timedelta(days=1) < out.next.enter):  # акции кончились
            out.end = END_FLOOR if below else END_PROMOS
            out.idle_price = max(step.price, th.anchor or step.price)
            out.next, blocked = x.start(d + timedelta(days=1), out.idle_price, up=False)
        out.raise_blocked += [t for t in blocked if t not in out.raise_blocked]
        break
    for st in out.steps:
        st.changes = x.changes(st)
    return out


def hold(offers: Iterable[Offer], current: Decimal | None, now: datetime, econ: Econ | None, th: Thresholds | None,
         *, price: Decimal | None = None, skip: Iterable[str] = (), extra_pct: Decimal = Decimal(0)) -> PricePlan:
    """«Одна цена»: рекомендованная (или своя — price), пока идут акции. Меняется, только когда меняется рекомендация:
    акция началась или кончилась. Акций нет — перерыв между ступенями, цена на это время — `idle_price`."""
    out = PricePlan([], None)
    if econ is None or th is None:
        return out
    x = _Days(offers, now, econ, th, extra_pct, skip)
    cur, prev, d = current, None, x.today
    while d <= x.horizon:
        want = price
        if price is None:
            best = [v.price for v in levels(x.aims, d, econ, th, extra_pct) if v.recommended]
            want = best[0] if best else None
        elif not x.inside(price, d):
            want = None
        if want is not None and cur is not None and want > cur and (stop := x.frozen(cur, d)):
            out.raise_blocked += [o.title for o in stop if o.title not in out.raise_blocked]
            want = cur if x.inside(cur, d) else None
        if want is None or prev is None or prev.price != want:
            if prev is not None:
                prev.exit, prev = d - timedelta(days=1), None
            if want is not None:
                prev = x.make(want, cur, d)
                out.steps.append(prev)
                cur = want
            elif out.steps and out.idle_price is None:
                out.end, out.idle_price = END_PROMOS, max(out.steps[-1].price, th.anchor or out.steps[-1].price)
        d = _next_event(x, d)
    for st in out.steps:
        st.changes = x.changes(st)
    return out


def _next_event(x: _Days, d: date) -> date:
    """Ближайший день после d, когда что-то меняется: акция началась, кончилась или заморозилась."""
    marks = [m for o in x.offers for m in (o.span[0], o.span[1] + timedelta(days=1) if o.span[1] < date.max else None,
                                           o.freeze_day) if m is not None and m > d]
    return min(marks, default=x.horizon + timedelta(days=1))

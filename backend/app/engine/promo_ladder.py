"""Лесенка акций (шаг 9.2, docs/PROMO_LADDER.md) — чистые расчёты, без БД и HTTP.

Сервис только предлагает: здесь — пороги товара, цены ступеней, лента цены покупателя по дням, список «что сделать»
и расписание защитного подъёма цены без скидок. Отправка в Ozon — services/promo_ladder (предпросмотр → кнопка).

Прибыль с 1 шт. — калькулятор 4.2: π(P) = α·P − β (α, β — engine/price_calculator.coefficients), маржа — π / P.
Решения владельца 01.12.2026:
- якорь цикла — целевая цена + 3 %, если Ozon разрешает, иначе — сколько разрешает;
- усиливающие — ниже предыдущей ступени хотя бы на 3 %, но не ниже нижней границы (маржа «низкой маржи»);
- правка 09.12.2026: шаг между ступенями — от 1 до 3 % (перепад 20–60 ₽ при цене около 1 800 ₽); ступени входят по
  очереди — следующая не раньше, чем предыдущая продержится 3 дня (меньше — если её акция кончается раньше), иначе
  покупатель сразу видит самую низкую цену и лесенка складывается в одну ступень;
- цена в акции всегда ниже цены без скидок; покупатель видит самую низкую цену из акций, где участвует товар;
- цикл кончается вместе с группой «якорь + усиливающие» или когда не осталось акций с маржой не ниже целевой — глубокие
  акции поднимаются до целевой, если Ozon разрешает, иначе из них выходят;
- цену без скидок лесенка поднимает только для защиты (ниже границы): до целевой + 10 %, +3 % раз в 3 дня, вместе с
  зачёркнутой, если она окажется не выше новой цены.
"""
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from itertools import pairwise

MSK = timezone(timedelta(hours=3))
CENT = Decimal("0.01")
RUBLE = Decimal(1)
HUNDRED = Decimal(100)
ZERO = Decimal(0)
URGENT = timedelta(hours=24)  # до срока меньше суток — красное напоминание
MAX_DAYS = 92  # лента — не дальше трёх месяцев

# роль ступени
ANCHOR, BOOSTER = "anchor", "booster"
# статус ступени
OK, BELOW_TARGET, FORBIDDEN, FROZEN, ENDED, NO_FIT = "ok", "below_target", "forbidden", "frozen", "ended", "no_fit"
USABLE = (OK, BELOW_TARGET)
PERMANENT_DAYS = 90  # дольше — постоянная акция (сезонные Ozon — до 1,5 месяца)
# какой порог задал цену ступени
BY_ANCHOR, BY_STEP, BY_OZON, BY_BASE, BY_OWNER = "anchor_goal", "step", "ozon", "base", "owner"
# правка 10.12.2026: ступень уже сделана (в т. ч. в кабинете Ozon) — цена как в Ozon; не сделанная — цена сохранённого плана
BY_DONE, BY_PLAN = "done", "plan"
# что сделать
JOIN, UPDATE, LEAVE, CABINET, WAIT, RAISE = "join", "update", "leave", "cabinet", "wait", "raise"
SENDABLE = (JOIN, UPDATE, LEAVE, RAISE)


def _ceil(v: Decimal, q: Decimal = CENT) -> Decimal:
    return v.quantize(q, ROUND_CEILING)


def _floor(v: Decimal, q: Decimal = CENT) -> Decimal:
    return v.quantize(q, ROUND_FLOOR)


def _half(v: Decimal, q: Decimal = CENT) -> Decimal:
    return v.quantize(q, ROUND_HALF_UP)


def rub(v: Decimal | None) -> str:
    if v is None:
        return "—"
    text = f"{_half(Decimal(v)):,.2f}".replace(",", " ").replace(".", ",")
    return text.removesuffix(",00") + " ₽"


def day_text(d: date | datetime | None) -> str:
    if d is None:
        return "—"
    if isinstance(d, datetime):
        d = d.astimezone(MSK).date()
    return f"{d:%d.%m}"


@dataclass(frozen=True)
class Settings:
    """Настройки лесенки магазина (docs/PROMO_LADDER.md, п. 1): запас якоря над целевой, шаг ступени, защитный подъём."""

    anchor_pct: Decimal = Decimal(3)
    step_pct: Decimal = Decimal(1)  # шаг между ступенями: не меньше (правка 09.12: было 3 %)
    raise_target_pct: Decimal = Decimal(10)
    raise_step_pct: Decimal = Decimal(3)
    raise_every_days: int = 3
    step_max_pct: Decimal = Decimal(3)  # шаг больше — предупреждение (перепад сделал Ozon или своя цена)
    hold_days: int = 3  # сколько дней держится ступень, прежде чем входить в следующую

    def error(self) -> str | None:
        """Текст для пользователя, если настройки не подходят; иначе None."""
        if not ZERO <= self.anchor_pct <= 50:
            return "Запас якоря над целевой ценой — от 0 до 50 %."
        if not Decimal("0.5") <= self.step_pct <= 50:
            return "Шаг между ступенями — от 0,5 до 50 %."
        if not self.step_pct <= self.step_max_pct <= 50:
            return "Наибольший шаг между ступенями — не меньше наименьшего и не больше 50 %."
        if not 1 <= self.hold_days <= 30:
            return "Сколько дней держится ступень — от 1 до 30."
        if not ZERO <= self.raise_target_pct <= 100:
            return "Запас защитного подъёма над целевой ценой — от 0 до 100 %."
        if not Decimal("0.5") <= self.raise_step_pct <= 20:
            return "Шаг защитного подъёма — от 0,5 до 20 % (больше 20 % за раз цену не меняем, §8)."
        if not 1 <= self.raise_every_days <= 30:
            return "Интервал защитного подъёма — от 1 до 30 дней."
        return None


@dataclass(frozen=True)
class Econ:
    """Экономика товара для лесенки: π(P) = α·P − β (калькулятор 4.2) и пороги пользователя."""

    alpha: Decimal
    beta: Decimal
    target_margin: Decimal  # %, «Настройки → Цены»
    low_margin: Decimal  # %, порог «низкой маржи» — нижняя граница (решение 4)
    cost_floor: Decimal | None = None  # себестоимость с НДС × 2 (§8)
    min_profit: Decimal = ZERO  # минимальная допустимая прибыль с продажи, ₽ (10.26)

    def profit(self, price: Decimal) -> Decimal:
        return _half(self.alpha * price - self.beta)

    def margin(self, price: Decimal) -> Decimal | None:
        if price is None or price <= 0:
            return None
        return _half((self.alpha * price - self.beta) / price * HUNDRED)


def price_for_margin(alpha: Decimal, beta: Decimal, margin_pct: Decimal) -> Decimal | None:
    """Цена, при которой маржа равна margin_pct (вверх до копейки, как calc.price_for_margin). Недостижима — None."""
    denominator = alpha - margin_pct / HUNDRED
    if alpha <= 0 or denominator <= 0:
        return None
    return max(_ceil(beta / denominator), ZERO)


@dataclass(frozen=True)
class Thresholds:
    """Пороги товара (п. 3): без убытка, нижняя граница (и чем задана), целевая и цель якоря."""

    breakeven: Decimal
    floor: Decimal
    floor_by: str  # margin — маржа «низкой маржи»; cost — себестоимость × 2; profit — минимальная прибыль
    target: Decimal | None  # None — целевая маржа недостижима
    anchor: Decimal | None


def thresholds(e: Econ, s: Settings) -> Thresholds | None:
    """None — при любой цене товар в минус (α ≤ 0) или граница недостижима."""
    breakeven = price_for_margin(e.alpha, e.beta, ZERO)
    low = price_for_margin(e.alpha, e.beta, e.low_margin)
    if breakeven is None or low is None:
        return None
    floors = [(low, "margin")]
    if e.cost_floor is not None:
        floors.append((e.cost_floor, "cost"))
    if e.min_profit and e.min_profit > 0:
        floors.append((max(_ceil((e.beta + e.min_profit) / e.alpha), ZERO), "profit"))
    floor, by = max(floors, key=lambda x: x[0])
    target = price_for_margin(e.alpha, e.beta, e.target_margin)
    anchor = _ceil(target * (1 + s.anchor_pct / HUNDRED)) if target is not None else None
    return Thresholds(breakeven, floor, by, target, anchor)


@dataclass(frozen=True)
class Promo:
    """Акция Ozon для товара: кандидат или участник (по последней синхронизации)."""

    key: str
    title: str
    start: datetime | None
    end: datetime | None
    freeze: datetime | None = None
    max_price: Decimal | None = None  # цена входа: максимальная цена для участия (О5)
    participating: bool = False
    current_price: Decimal | None = None  # цена в акции, если товар участвует
    manual: bool = False  # участвует не по автодобавлению Ozon: вошли через сервис или сами в кабинете
    whole_stock: bool = False
    boosting: bool = False  # «Эластичный» / «Максимальный бустинг» — выход только через кабинет (О8)
    since: datetime | None = None  # участвует с (когда сервис впервые увидел участие)
    common_price: bool = False  # 9.2b: цена в акции — общая предельная цена товара; своей цены ступени быть не может

    @property
    def start_day(self) -> date | None:
        return self.start.astimezone(MSK).date() if self.start else None

    @property
    def end_day(self) -> date | None:
        """Последний день акции. Конец ровно в 00:00 — акция кончилась накануне (у Ozon «12.12 — только один день!»
        идёт до 13.12 00:00: её день — 12.12, правка 10.12.2026)."""
        if self.end is None:
            return None
        end = self.end.astimezone(MSK)
        return (end - timedelta(microseconds=1)).date() if end.time() == time() else end.date()

    def ended(self, now: datetime) -> bool:
        return self.end is not None and self.end < now

    def frozen(self, now: datetime) -> bool:
        return self.freeze is not None and self.freeze <= now

    def active_on(self, d: date) -> bool:
        return (self.start_day is None or self.start_day <= d) and (self.end_day is None or d <= self.end_day)

    def span(self) -> tuple[date, date]:
        return (self.start_day or date.min, self.end_day or date.max)

    @property
    def permanent(self) -> bool:
        """Постоянная акция («Эластичный бустинг. Без ограничения срока действия»): идёт дольше PERMANENT_DAYS. Она не
        держит цикл лесенки открытым — иначе «все акции цикла прошли» не наступит никогда (правка владельца 17.12)."""
        return self.start_day is not None and self.end_day is not None \
            and (self.end_day - self.start_day).days > PERMANENT_DAYS


@dataclass(frozen=True)
class Choice:
    """Выбор владельца: акция в плане, своё место среди усиливающих группы, своя цена."""

    key: str
    order: int | None = None
    price: Decimal | None = None
    days: int | None = None  # сколько дней держится ступень (правка 10.12); нет — «Настройки лесенки»


@dataclass
class Step:
    promo: Promo
    group: int  # номер группы (цикла), с 1
    role: str  # ANCHOR | BOOSTER
    position: int  # место в группе, с 1 (якорь — 1)
    goal: Decimal | None  # цель: у якоря — целевая + запас, дальше — предыдущая ступень × (1 − шаг)
    upper: Decimal | None  # потолок: min(цена входа Ozon; цена без скидок − 0,01)
    auto_price: Decimal | None  # цена по расчёту
    owner_price: Decimal | None  # своя цена владельца
    price: Decimal | None  # цена ступени (своя или по расчёту); у замороженного участия — какая будет на деле
    binding: str | None  # какой порог задал цену
    status: str
    margin: Decimal | None = None
    profit: Decimal | None = None
    discount_pct: Decimal | None = None  # скидка от цены без скидок
    whole_stock_profit: Decimal | None = None
    warnings: list[str] = field(default_factory=list)
    # очередь по времени (правка 09.12): с какого дня ступень — цена покупателя, с какого дня отправлять вход (раньше —
    # если акция начнётся как раз в её день), до какого момента войти, до какого дня (не включая) она держится
    enter_day: date | None = None
    send_from: date | None = None
    enter_to: datetime | None = None
    hold_until: date | None = None
    # правка 10.12: до какого дня (включительно) ступень — цена покупателя; следующая входит на следующий день
    exit_day: date | None = None
    days: int | None = None  # свой срок ступени у владельца
    # правка 17.12: ступень уже в Ozon — с какого дня товар в акции (факт); её очередь (enter_day) может быть позже
    in_ozon_from: date | None = None
    new_cycle: str | None = None  # правка 17.12: с этой ступени новый цикл — «floor» (нижняя граница) или «time» (акции прошли)

    @property
    def usable(self) -> bool:
        return self.status in USABLE


def _rank(p: Promo) -> tuple:
    return (-(p.max_price or ZERO), p.key)


def _available(p: Promo, day: date, now: datetime, floor: Decimal | None) -> bool:
    """Акция может стать ступенью в этот день: идёт, в неё можно войти (не заморожена или товар уже в ней) и Ozon
    разрешает цену не ниже нижней границы."""
    if p.ended(now) or not p.active_on(day):
        return False
    if not p.participating and p.frozen(now):
        return False
    return floor is None or p.max_price is None or p.max_price >= floor or p.participating


def _auto_chain(chosen: list[Promo], days: dict[str, int], s: Settings, today: date, now: datetime,
                floor: Decimal | None) -> list[Promo]:
    """Порядок ступеней по умолчанию (правка владельца 17.12.2026): лесенка идёт во времени, и в каждый день очереди
    следующей ступенью становится самая дорогая по цене входа акция из доступных в этот день. Первая — якорь: самая
    дорогая из идущих в начале. После якоря акция, которая кончится раньше следующего дня очереди, — первой (иначе
    пропадёт). Нет доступных — ждём ближайшую, что начнётся; ни одной — остальные в конец по цене."""
    rest, out, day = list(chosen), [], today
    while rest:
        live = [p for p in rest if _available(p, day, now, floor)]
        if not live:
            later = [p.start_day for p in rest if p.start_day is not None and p.start_day > day and not p.ended(now)]
            if later:
                day = min(later)
                continue
            out += sorted(rest, key=_rank)
            break
        # после якоря: акция, которая кончится раньше следующего дня очереди, — сейчас, иначе её не будет вовсе
        soon = [p for p in live if out and p.end_day is not None and p.end_day < day + timedelta(days=s.hold_days)]
        pick = min(soon or live, key=_rank)
        out.append(pick)
        rest.remove(pick)
        nxt = day + timedelta(days=days.get(pick.key) or s.hold_days)
        if pick.end_day is not None:
            nxt = min(nxt, pick.end_day + timedelta(days=1))
        day = max(nxt, day + timedelta(days=1))
    return out


def chain(promos: list[Promo], choices: list[Choice], s: Settings, now: datetime,
          floor: Decimal | None = None) -> list[Promo]:
    """Ступени по порядку. Порядок владельца (стрелки) главнее; без него — по цене входа среди доступных в день очереди
    (`_auto_chain`). Добавленная без места акция встаёт туда, где её поставил бы порядок по умолчанию."""
    by_key = {p.key: p for p in promos}
    chosen = [by_key[c.key] for c in choices if c.key in by_key]
    order = {c.key: c.order for c in choices if c.order is not None and c.key in by_key}
    days = {c.key: c.days for c in choices if c.days}
    auto = _auto_chain(chosen, days, s, now.astimezone(MSK).date(), now, floor)
    if not order:
        return auto
    out = sorted((p for p in chosen if p.key in order), key=lambda p: (order[p.key], *_rank(p)))
    for i, p in enumerate(auto):
        if p.key in order:
            continue
        before = {q.key for q in auto[:i]}
        at = max((n for n, q in enumerate(out) if q.key in before), default=-1) + 1
        out.insert(at, p)
    return out


def plan(
    promos: list[Promo], choices: list[Choice], price: Decimal | None, th: Thresholds, e: Econ, s: Settings,
    now: datetime, on_hand: int = 0, planned: dict[str, Decimal] | None = None,
) -> list[Step]:
    """Ступени плана: цена каждой — ближе всего к цели в пределах того, что разрешает Ozon (п. 4).

    Правка 10.12.2026: ступень, в которой товар уже участвует не по автодобавлению Ozon (вошли через сервис или сами в
    кабинете), — выполнена по цене в Ozon, сервис её не «исправляет». planned — цены сохранённого плана: не сделанная
    ступень сохраняет свою цену, пока та допустима (не выше потолка, ниже предыдущей ступени, не ниже границы)."""
    owner = {c.key: c.price for c in choices if c.price is not None}
    own_days = {c.key: c.days for c in choices if c.days}
    base_cap = price - CENT if price is not None and price > 0 else None
    step_share = 1 - s.step_pct / HUNDRED
    today = now.astimezone(MSK).date()
    out: list[Step] = []
    # правка 17.12: одна цепочка ступеней во времени; цикл кончается, когда следующей ступени пришлось бы уйти ниже
    # нижней границы, — с неё начинается новый цикл: цена снова от цели якоря
    g, pos = 1, 0
    prev: Decimal | None = None
    free: date | None = None  # с какого дня может стать ценой покупателя следующая ступень
    ends: list[date | None] = []  # до какого дня идут акции ступеней текущего цикла
    for p in chain(promos, choices, s, now, th.floor):
        caps = [x for x in (p.max_price, base_cap) if x is not None and x > 0]
        upper = min(caps) if caps else None
        # день, когда до ступени дойдёт очередь (как в `_schedule`)
        seen = p.since.astimezone(MSK).date() if p.participating and p.since else today
        turn = max(x for x in (seen, p.start_day, free) if x is not None)
        why = None
        if prev is not None and ends and all(x is not None and x < turn for x in ends):
            why = "time"  # все (сезонные) акции цикла прошли — новый цикл
        elif prev is not None and p.key not in owner and _floor(prev * step_share) < th.floor \
                and (upper is None or upper >= th.floor):
            why = "floor"  # дошли до нижней границы — новый цикл
        if why:
            g, pos, prev, ends = g + 1, 0, None, []
        pos += 1
        role = ANCHOR if pos == 1 else BOOSTER
        goal = th.anchor if prev is None else _floor(prev * step_share)
        auto = min(x for x in (goal, upper) if x is not None) if (goal is not None or upper is not None) else None
        if auto is None:
            binding = None
        elif goal is not None and auto == goal:
            binding = BY_ANCHOR if prev is None else BY_STEP
        elif p.max_price is not None and auto == p.max_price and (base_cap is None or p.max_price <= base_cap):
            binding = BY_OZON
        else:
            binding = BY_BASE
        mine = owner.get(p.key)
        value = mine if mine is not None else auto
        done = mine is None and p.participating and p.manual and p.current_price is not None
        kept = planned.get(p.key) if planned and mine is None and not done else None
        if done:
            value, binding = p.current_price, BY_DONE
        elif kept is not None and kept >= th.floor and (upper is None or kept <= upper) \
                and (prev is None or kept < prev):
            value, binding = kept, BY_PLAN
        step = Step(p, g, role, pos, goal, upper, auto, mine, value, BY_OWNER if mine is not None else binding, OK,
                    days=own_days.get(p.key), new_cycle=why)
        _judge(step, prev, price, th, e, s, now, on_hand)
        _schedule(step, free, today, s, now)
        out.append(step)
        if step.status != NO_FIT and (step.usable or (p.participating and not p.ended(now)
                                                      and step.price is not None)):
            prev = step.price
            if not p.permanent:  # постоянная акция цикл не держит
                ends.append(p.end_day)
            if step.hold_until is not None:
                free = step.hold_until if free is None else max(free, step.hold_until)
    _exits(out)
    _cycle_notes(out)
    return out


def _cycle_notes(steps: list[Step]) -> None:
    """Предупреждения по цепочке (правка 17.12): новый цикл — какие ступени прошлого цикла ещё будут идти в день его
    входа (их цену поднять или выйти, иначе покупатель увидит её); ступень с ценой Ozon выше предыдущей — «поставьте
    раньше»."""
    queued = [st for st in steps if st.enter_day is not None and st.status != NO_FIT]
    for st in queued:
        if st.role == ANCHOR and st.group > 1:
            # ступени прошлых циклов, что ещё идут в день входа и дешевле нового якоря: покупатель увидит их цену
            still = [o for o in queued if o.group < st.group and (o.promo.end_day is None
                                                                  or o.promo.end_day >= st.enter_day)
                     and (st.price is None or o.price is None or o.price < st.price)]
            if not still:
                continue  # акции прошлого цикла прошли — новый цикл сам собой, делать ничего не нужно
            text = (f"Новый цикл {st.group}: прошлый дошёл до нижней границы — цена снова от цели якоря."
                    if st.new_cycle == "floor" else
                    f"Новый цикл {st.group}: сезонные акции прошлого цикла закончились — цена снова от цели якоря.")
            if still:
                text += (" В день входа поднимите цену или выйдите из ступеней прошлого цикла, которые ещё идут: "
                         + ", ".join(f"«{o.promo.title}» ({'постоянная' if o.promo.permanent else 'до ' + day_text(o.promo.end_day)}, "
                                     f"{rub(o.price)})" for o in still)
                         + " — иначе покупатель увидит их цену. Сервис напомнит.")
            st.warnings.append(text)
    for a, b in pairwise(queued):
        if b.group == a.group and b.binding == BY_STEP and b.upper is not None and a.price is not None \
                and b.upper > a.price and a.binding in (BY_OZON, BY_BASE):
            b.warnings.append(f"Ozon разрешает в этой акции до {rub(b.upper)}, а предыдущая ступень — "
                              f"{rub(a.price)}: поставьте эту акцию раньше, и лесенка начнётся выше.")


def _exits(steps: list[Step]) -> None:
    """Правка 10.12: окна ступеней не налезают друг на друга — ступень «выходит» накануне дня, когда входит следующая
    (покупатель с этого дня видит цену следующей); последняя — свои дни владельца или до конца своей акции."""
    queued = [st for st in steps if st.enter_day is not None]
    for i, st in enumerate(queued):
        nxt = queued[i + 1] if i + 1 < len(queued) else None
        end = st.promo.end_day
        if st.days and end is not None and st.enter_day + timedelta(days=st.days - 1) > end:
            st.warnings.append(f"Ozon проводит акцию до {day_text(end)} — ступень продержится "
                               f"{(end - st.enter_day).days + 1} дн., а не {st.days}.")
        if nxt is not None:
            last = nxt.enter_day - timedelta(days=1)
            if end is not None and end < last and nxt.group == st.group:  # внутри цикла: кончится раньше следующей
                nxt.warnings.append(
                    f"Разрыв: «{st.promo.title}» идёт до {day_text(end)}, а эта ступень — с {day_text(nxt.enter_day)}; "
                    f"с {day_text(end + timedelta(days=1))} по {day_text(last)} цены ступени нет — покупатель "
                    "увидит цену без скидок или другой акции.")
        elif st.days:
            last = st.enter_day + timedelta(days=st.days - 1)
        else:
            last = end
        if last is not None and end is not None:
            last = min(last, end)
        st.exit_day = max(last, st.enter_day) if last is not None else None


def _schedule(step: Step, free: date | None, today: date, s: Settings, now: datetime) -> None:
    """Очередь ступени (правка 09.12): цена покупателя — самая низкая из идущих акций, поэтому более дешёвая ступень
    входит, только когда предыдущая продержалась hold_days (или её акция кончилась). Вход раньше начала акции безвреден,
    если акция начнётся как раз в день ступени. Не успеть войти до заморозки или конца — «не помещается»."""
    p = step.promo
    if p.ended(now):
        return
    end_after = p.end_day + timedelta(days=1) if p.end_day is not None else None
    days = step.days or s.hold_days
    hold = timedelta(days=days)
    if p.participating:
        # уже в Ozon (правка 17.12): день входа — факт, а её очередь — по дням и порядку ступеней перед ней; вошла
        # раньше очереди — до своего дня не должна быть дешевле идущей ступени (действие — в «Что сделать»)
        seen = max(x for x in (p.since.astimezone(MSK).date() if p.since else today, p.start_day) if x is not None)
        step.in_ozon_from = seen
        day = seen if free is None else max(seen, free)
        if p.end_day is not None and day > p.end_day:
            step.status = NO_FIT
            step.warnings.append(
                f"Не помещается в лесенку: очередь этой ступени — с {day_text(day)}, а акция идёт до "
                f"{day_text(p.end_day)}. Товар в ней уже с {day_text(seen)} по {rub(p.current_price)}. Поменяйте "
                "порядок, уменьшите дни у ступеней перед ней или уберите акцию из плана.")
            return
        step.enter_day = day
        step.hold_until = min(x for x in (day + hold, end_after) if x is not None)
        return
    if not step.usable:
        return
    day = max(today, p.start_day or today, free or today)
    send = today if p.start_day is not None and p.start_day == day and day > today else day
    deadline = p.freeze or p.end
    late = p.end_day is not None and day > p.end_day  # очередь — уже после последнего дня акции
    if late or (deadline is not None and max(now, datetime.combine(send, time(), MSK)) >= deadline):
        step.status = NO_FIT
        step.warnings.append(
            f"Не помещается в лесенку: очередь этой ступени — с {day_text(day)} (каждая ступень держится "
            f"{s.hold_days} дн.), а войти в акцию можно только до {deadline.astimezone(MSK):%d.%m %H:%M}. Поменяйте "
            "порядок, уберите акцию из плана или уменьшите дни у ступеней перед ней.")
        return
    step.enter_day, step.send_from, step.enter_to = day, send, deadline
    step.hold_until = min(x for x in (day + hold, end_after) if x is not None)


def _judge(step: Step, prev: Decimal | None, price: Decimal | None, th: Thresholds, e: Econ, s: Settings,
           now: datetime, on_hand: int) -> None:
    p, w = step.promo, step.warnings
    if p.ended(now):
        step.status = ENDED
        w.append(f"Акция закончилась {day_text(p.end)}.")
        return
    if p.participating and p.frozen(now) and step.price is not None and p.current_price is not None \
            and step.price > p.current_price:
        w.append(f"Акция заморожена с {day_text(p.freeze)}: цену в ней не поднять — остаётся {rub(p.current_price)}.")
        step.price = p.current_price
    value = step.price
    if value is None:
        step.status = FORBIDDEN
        w.append("Нет цены: Ozon не сообщил цену входа, а цены без скидок нет.")
        return
    if not p.participating and p.frozen(now):
        step.status = FROZEN
        w.append(f"Акция заморожена с {day_text(p.freeze)} — войти в неё уже нельзя.")
    elif step.owner_price is not None and step.upper is not None and step.owner_price > step.upper:
        step.status = FORBIDDEN
        w.append(f"Своя цена выше потолка {rub(step.upper)}: Ozon в акцию выше не примет, а цена в акции должна быть "
                 "ниже цены без скидок.")
    elif value < th.floor:
        step.status = FORBIDDEN
        if step.owner_price is None and step.upper is not None and step.upper < th.floor:
            w.append(f"Ozon разрешает не выше {rub(step.upper)} — это ниже нижней границы {rub(th.floor)}.")
        else:
            w.append(f"Цена {rub(value)} ниже нижней границы {rub(th.floor)}.")
    else:
        m = e.margin(value)
        step.status = BELOW_TARGET if m is not None and m < e.target_margin else OK
        if step.role == ANCHOR and th.target is not None and value < th.target and step.owner_price is None:
            w.append(f"Ниже целевой {rub(th.target)}: " + ("так стоит в Ozon." if step.binding == BY_DONE
                                                           else "Ozon больше не даёт."))
    if step.owner_price is not None and prev is not None and step.owner_price >= prev:
        w.append(f"Своя цена не ниже предыдущей ступени ({rub(prev)}) — лесенки здесь не получится.")
    elif step.binding == BY_DONE and prev is not None and value >= prev:
        w.append(f"В Ozon цена {rub(value)} — не ниже предыдущей ступени ({rub(prev)}): покупатель увидит цену "
                 "предыдущей, лесенки здесь не получится.")
    elif prev is not None and step.status in USABLE and prev - value > _ceil(prev * s.step_max_pct / HUNDRED):
        drop = prev - value
        by_ozon = step.binding == BY_OZON or (p.max_price is not None and value == p.max_price)
        by_base = step.binding == BY_BASE or (price is not None and value == price - CENT)
        why = ("так задана своя цена" if step.owner_price is not None
               else "так стоит в Ozon" if step.binding == BY_DONE
               else f"Ozon разрешает в этой акции не выше {rub(p.max_price)}" if by_ozon
               else f"цена в акции должна быть ниже цены без скидок {rub(price)}" if by_base
               else "так в сохранённом плане")
        w.append(f"Перепад с предыдущей ступени — {rub(drop)} ({_pct(_half(drop / prev * HUNDRED))}), больше шага "
                 f"{_pct(s.step_max_pct)}: {why}.")
    step.margin, step.profit = e.margin(value), e.profit(value)
    if price:
        step.discount_pct = _half((price - value) / price * HUNDRED, Decimal("0.1"))
    if p.whole_stock and on_hand > 0:
        step.whole_stock_profit = _half(step.profit * on_hand)


def recommend(
    promos: list[Promo], price: Decimal | None, th: Thresholds, e: Econ, s: Settings, now: datetime,
) -> list[Choice]:
    """Что сервис предлагает первым (п. 4): акции, где товар — кандидат, не закончились и не заморожены; группы по датам;
    в план — ступени с ценой не ниже границы. Без ступени «нельзя» группы пересобираются заново.
    Правка 09.12: ступень, которой не хватает места в очереди по дням (обычно короткая акция), сервис пробует поставить
    раньше среди усиливающих — берёт место, где в план входит больше ступеней; не помещается нигде — не предлагает."""
    pool = [p for p in promos if not p.participating and not p.ended(now) and not p.frozen(now)]
    keys: list[str] | None = None  # свой порядок цепочки, когда порядок по умолчанию пришлось менять

    def choices_of(pool_: list[Promo], keys_: list[str] | None) -> list[Choice]:
        return [Choice(p.key, keys_.index(p.key) + 1 if keys_ and p.key in keys_ else None) for p in pool_]

    def calc(pool_: list[Promo], keys_: list[str] | None) -> list[Step]:
        return plan(pool_, choices_of(pool_, keys_), price, th, e, s, now)

    for _ in range(3 * len(pool) + 3):
        steps = calc(pool, keys)
        bad = {st.promo.key for st in steps if not st.usable and st.status != NO_FIT}
        if bad:
            pool = [p for p in pool if p.key not in bad]
            keys = [k for k in keys if k not in bad] if keys else None
            continue
        misfit = next((st for st in steps if st.status == NO_FIT), None)
        if misfit is None:
            break
        current = [st.promo.key for st in steps]
        base = sum(st.usable for st in steps)
        best: tuple[int, list[str]] | None = None
        for i in range(len(current)):  # правка 17.12: место — в любой точке цепочки, и якорем тоже
            trial = [k for k in current if k != misfit.promo.key]
            trial.insert(i, misfit.promo.key)
            got = sum(st.usable for st in calc(pool, trial))
            if got > base and (best is None or got > best[0]):
                best = (got, trial)
        if best is not None:
            keys = best[1]
        else:
            pool = [p for p in pool if p.key != misfit.promo.key]
            keys = [k for k in current if k != misfit.promo.key] if keys else None
    # порядок — явно, местом в цепочке: иначе завтра порядок по умолчанию считался бы от другого дня и перестроился
    return [Choice(st.promo.key, n) for n, st in enumerate(calc(pool, keys), start=1)]


# ── лента по дням (п. 5) ──
@dataclass(frozen=True)
class Day:
    day: date
    price: Decimal  # цена покупателя: самая низкая из идущих акций, иначе цена без скидок
    keys: tuple[str, ...]  # какие акции идут
    lowest: str | None  # какая акция даёт цену покупателя
    below_floor: bool
    anchor_broken: bool  # якорь плана идёт, но акция не по плану ниже него
    gap: bool  # внутри плана, а акций нет


def projected(steps: list[Step], todo: list["Todo"], outside: list[Promo], now: datetime
              ) -> dict[str, tuple[Promo, Decimal, date | None, Decimal | None]]:
    """Какие акции, по какой цене и с какого дня будут у товара, если делать «Что сделать» в свой день: ступени плана —
    по их цене с дня очереди, акции не по плану — поднятые или убранные; замороженные — как есть. Четвёртое — цена до
    дня очереди у ступени, которая уже в Ozon (правка 17.12: как сейчас в Ozon или поднятая до очереди)."""
    today = now.astimezone(MSK).date()
    out: dict[str, tuple[Promo, Decimal, date | None, Decimal | None]] = {}
    actions = {t.key: t for t in todo if t.key}
    for st in steps:
        p = st.promo
        if p.ended(now):
            continue
        t = actions.get(p.key)
        now_value = t.price if t is not None and t.hold and t.price is not None else p.current_price
        if st.usable and st.price is not None:
            if not p.participating:
                out[p.key] = (p, st.price, st.enter_day, None)
            elif st.enter_day is not None and st.enter_day > today and now_value is not None:
                out[p.key] = (p, st.price, st.enter_day, now_value)  # до очереди — как в Ozon (или поднятая)
            else:
                out[p.key] = (p, st.price, None, None)
        elif p.participating and now_value is not None:  # в плане, но ступень «нельзя» — как есть в Ozon
            out[p.key] = (p, now_value, None, None)
    plan_keys = {st.promo.key for st in steps}
    for p in outside:
        if p.key in plan_keys or p.ended(now) or p.current_price is None:
            continue
        t = actions.get(p.key)
        if t is not None and t.kind == LEAVE:
            continue
        out[p.key] = (p, t.price if t is not None and t.kind == UPDATE and t.price is not None else p.current_price,
                      None, None)
    # ступень плана, которую надо поднять или убрать после конца цикла
    for key, t in actions.items():
        if key in out and key in plan_keys:
            if t.kind == LEAVE:
                out.pop(key)
            elif t.kind == UPDATE and t.price is not None and t.deep:
                out[key] = (out[key][0], t.price, out[key][2], None)
    return out


def timeline(
    steps: list[Step], todo: list["Todo"], outside: list[Promo], price: Decimal | None, th: Thresholds, today: date,
    now: datetime,
) -> list[Day]:
    """Цена покупателя по дням с сегодня до конца последней акции (не дальше MAX_DAYS): самая низкая из идущих акций,
    но не выше цены без скидок (правка 17.12: акция дороже цены без скидок цену не снижает)."""
    items = projected(steps, todo, outside, now)
    if not items:
        return []
    last = max((p.end_day or today) for p, _, _, _ in items.values())
    last = min(last, today + timedelta(days=MAX_DAYS - 1))
    anchors = {st.promo.key: st.price for st in steps if st.role == ANCHOR and st.usable}
    plan_keys = {st.promo.key for st in steps if st.usable}
    plan_days = [(max(p.span()[0], frm or date.min), p.span()[1]) for key, (p, _, frm, _) in items.items()
                 if key in plan_keys]
    first_plan = min((max(a, today) for a, _ in plan_days), default=None)
    last_plan = max((b for _, b in plan_days), default=None)
    out = []
    d = today
    while d <= last:
        live = []
        for key, (p, v, frm, before) in items.items():
            if not p.active_on(d):
                continue
            if frm is None or d >= frm:
                live.append((v, key))
            elif before is not None:
                live.append((before, key))
        if live:
            value, lowest = min(live, key=lambda x: (x[0], x[1]))
            if price is not None and price > 0 and price <= value:
                value, lowest = price, None  # цена без скидок ниже — акции цену не снижают
        else:
            value, lowest = (price if price is not None else ZERO), None
        broken = lowest is not None and any(key in anchors and value < anchors[key] and lowest not in plan_keys
                                            for _, key in live)
        gap = not live and first_plan is not None and first_plan <= d <= last_plan
        out.append(Day(d, value, tuple(sorted(k for _, k in live)), lowest, value < th.floor, broken, gap))
        d += timedelta(days=1)
    return out


@dataclass(frozen=True)
class Segment:
    """Отрезок ленты с одной ценой покупателя и одним набором акций — для экрана и текста."""

    start: date
    end: date
    price: Decimal
    keys: tuple[str, ...]
    lowest: str | None
    below_floor: bool
    anchor_broken: bool
    gap: bool


def visible(days: list[Day]) -> dict[str, list[tuple[date, date]]]:
    """Когда цена акции — цена покупателя: отрезки дней по акциям (у акции может быть несколько отрезков)."""
    out: dict[str, list[tuple[date, date]]] = {}
    for d in days:
        if d.lowest is None:
            continue
        r = out.setdefault(d.lowest, [])
        if r and r[-1][1] + timedelta(days=1) == d.day:
            r[-1] = (r[-1][0], d.day)
        else:
            r.append((d.day, d.day))
    return out


def segments(days: list[Day]) -> list[Segment]:
    out: list[Segment] = []
    for d in days:
        if out and out[-1].price == d.price and out[-1].keys == d.keys and out[-1].end + timedelta(days=1) == d.day:
            out[-1] = Segment(out[-1].start, d.day, *(getattr(out[-1], f) for f in (
                "price", "keys", "lowest", "below_floor", "anchor_broken", "gap")))
        else:
            out.append(Segment(d.day, d.day, d.price, d.keys, d.lowest, d.below_floor, d.anchor_broken, d.gap))
    return out


# ── «Что сделать» (п. 5–7) ──
@dataclass
class Todo:
    kind: str
    key: str | None  # акция; у подъёма цены без скидок — None
    title: str  # что сделать — коротко
    reason: str  # почему
    price: Decimal | None = None  # новая цена: в акции или без скидок
    current: Decimal | None = None
    old_price: Decimal | None = None  # подъём: новая зачёркнутая
    deadline: datetime | None = None  # крайний срок
    best_before: datetime | None = None  # лучше до (начало акции)
    due_at: datetime | None = None  # подъём: не раньше (раньше нельзя)
    enter_day: date | None = None  # вход: с какого дня ступень — цена покупателя (очередь лесенки)
    enter_from: datetime | None = None  # вход: по лесенке — не раньше (раньше можно, с предупреждением)
    exit_day: date | None = None  # последний день ступени (правка 10.12)
    urgent: bool = False
    deep: bool = False  # акция ниже якоря / после конца цикла
    step_no: int | None = None  # подъём: шаг k из N
    steps_total: int | None = None
    hold: bool = False  # правка 17.12: поднять цену ступени, вошедшей раньше очереди, до цены идущей ступени
    locked: bool = False  # 9.2b: акция с общей предельной ценой — лесенка её цену не отправляет

    @property
    def sendable(self) -> bool:
        return self.kind in SENDABLE and not self.locked

    def ready(self, now: datetime) -> bool:
        """Можно отправить сейчас: это действие, а у подъёма — подошёл день шага."""
        return self.sendable and all(x is None or x <= now for x in (self.due_at, self.enter_from))


@dataclass(frozen=True)
class RaiseState:
    """Идущий защитный подъём: цена и зачёркнутая в его начале, когда Ozon принял последний шаг."""

    start_price: Decimal
    start_old_price: Decimal | None
    last_at: datetime | None


@dataclass(frozen=True)
class RaiseStep:
    price: Decimal
    old_price: Decimal | None  # новая зачёркнутая на этом шаге


def raise_target(th: Thresholds, s: Settings) -> Decimal | None:
    """S = ⌈P_T × (1 + z)⌉ — до рубля вверх."""
    return _ceil(th.target * (1 + s.raise_target_pct / HUNDRED), RUBLE) if th.target is not None else None


def raise_steps(price: Decimal, old_price: Decimal | None, th: Thresholds, s: Settings,
                state: RaiseState | None = None) -> list[RaiseStep]:
    """Оставшиеся шаги защитного подъёма от нынешней цены (п. 7). Зачёркнутая поднимается сразу до ⌈S × O₀ / P₀⌉ на
    шаге, где новая цена окажется не ниже неё."""
    target = raise_target(th, s)
    if target is None or price is None or price <= 0 or price >= target:
        return []
    p0 = state.start_price if state is not None else price
    o0 = state.start_old_price if state is not None else old_price
    final_old = _ceil(target * o0 / p0, RUBLE) if o0 and o0 > 0 and p0 > 0 else None
    out, cur, old = [], price, (old_price if old_price and old_price > 0 else None)
    grow = 1 + s.raise_step_pct / HUNDRED
    while cur < target:
        nxt = min(_half(cur * grow), target)
        new_old = None
        if old is not None and nxt >= old:
            new_old = max(final_old or ZERO, _ceil(nxt + RUBLE, RUBLE))
            old = new_old
        out.append(RaiseStep(nxt, new_old))
        cur = nxt
    return out


def raising(price: Decimal | None, th: Thresholds, s: Settings, state: RaiseState | None) -> bool:
    """Нужен защитный подъём: цена без скидок ниже границы или идущий подъём ещё не дошёл до цели."""
    if price is None or price <= 0:
        return False
    target = raise_target(th, s)
    return price < th.floor or (state is not None and target is not None and price < target)


def _deep(p: Promo, th: Thresholds, price: Decimal | None, now: datetime, why: str) -> Todo:
    """Акция ниже якоря или глубокая после конца цикла (п. 5–6): поднять в ней цену до целевой, выйти или ждать."""
    cur = p.current_price
    if p.frozen(now):
        return Todo(WAIT, p.key, f"«{p.title}»: ждать до {day_text(p.end)}",
                    f"{why} Акция заморожена с {day_text(p.freeze)} — ни поднять цену, ни выйти; до "
                    f"{day_text(p.end)} покупатель видит {rub(cur)}.", current=cur, deadline=p.end, deep=True)
    caps = [x for x in (th.anchor, p.max_price, price - CENT if price else None) if x is not None]
    new = min(caps) if caps and p.max_price is not None else None
    if new is not None and th.target is not None and new >= th.target and (cur is None or new > cur):
        return Todo(UPDATE, p.key, f"Поднять цену в «{p.title}» до {rub(new)}",
                    f"{why} Ozon разрешает в этой акции до {rub(p.max_price)} — поднимаем до цели якоря, не выходя.",
                    price=new, current=cur, deadline=p.freeze or p.end, deep=True)
    if p.boosting:
        return Todo(CABINET, p.key, f"Убрать из «{p.title}» в кабинете Ozon",
                    f"{why} Из бустинга Ozon выводит не выходом, а ценой в акции — сделайте это в кабинете Ozon.",
                    current=cur, deep=True)
    allowed = f"Ozon разрешает не выше {rub(p.max_price)}" if p.max_price else "Ozon не сообщил цену входа"
    return Todo(LEAVE, p.key, f"Выйти из «{p.title}»",
                f"{why} {allowed} — до целевой {rub(th.target)} не поднять, поэтому выходим.",
                current=cur, deadline=p.end, deep=True)


def _guard(steps: list[Step], price: Decimal | None, today: date, now: datetime) -> tuple[Decimal | None, set[str]]:
    """Цена покупателя по плану сегодня — цена идущей ступени (её очередь включает сегодня), не выше цены без скидок;
    и какие ступени идут. Ступень, вошедшая в Ozon раньше очереди, не должна быть дешевле (правка 17.12)."""
    active = [st for st in steps if st.status != NO_FIT and st.enter_day is not None and st.enter_day <= today
              and (st.exit_day is None or today <= st.exit_day) and not st.promo.ended(now)]
    prices = [st.price if st.usable else st.promo.current_price if st.promo.participating else None for st in active]
    prices = [x for x in prices if x is not None]
    guard = min(prices) if prices else None
    if guard is not None and price:
        guard = min(guard, price - CENT)
    return guard, {st.promo.key for st in active}


def _hold(st: Step, guard: Decimal, today: date, now: datetime) -> Todo:
    """Ступень уже в Ozon дешевле идущей, а её очередь не сейчас: покупатель видит её цену раньше времени — поднять
    цену в акции до цены идущей ступени (в свой день — цена ступени); не даёт Ozon — выйти; заморожена — ждать."""
    p, cur = st.promo, st.promo.current_price
    turn = (f"её очередь — с {day_text(st.enter_day)}" if st.enter_day is not None and st.enter_day > today
            else "её очередь прошла" if st.enter_day is not None else "в лесенку по очереди она не помещается")
    why = (f"Товар в «{p.title}» с {day_text(st.in_ozon_from)} по {rub(cur)} — дешевле идущей ступени ({rub(guard)}), "
           f"а {turn}: покупатель видит эту цену раньше времени.")
    if p.frozen(now):
        return Todo(WAIT, p.key, f"«{p.title}»: ждать до {day_text(p.end)}",
                    f"{why} Акция заморожена с {day_text(p.freeze)} — цену в ней не поднять.", current=cur,
                    deadline=p.end, exit_day=st.exit_day)
    if p.max_price is not None and p.max_price >= guard:
        when = " — до её очереди" if st.enter_day is not None and st.enter_day > today else ""
        return Todo(UPDATE, p.key, f"Поднять цену в «{p.title}» до {rub(guard)}{when}",
                    f"{why} Поднимаем до цены идущей ступени, не выходя; в её день — цена ступени.",
                    price=guard, current=cur, deadline=p.freeze or p.end, exit_day=st.exit_day, hold=True,
                    urgent=_soon(p.freeze, now))
    allowed = f"Ozon разрешает в акции не выше {rub(p.max_price)}" if p.max_price else "Ozon не сообщил цену входа"
    if p.boosting:
        return Todo(CABINET, p.key, f"Убрать из «{p.title}» в кабинете Ozon",
                    f"{why} {allowed} — до {rub(guard)} не поднять; из бустинга Ozon выводит в кабинете.",
                    current=cur, exit_day=st.exit_day)
    return Todo(LEAVE, p.key, f"Выйти из «{p.title}»", f"{why} {allowed} — до {rub(guard)} не поднять, поэтому выходим.",
                current=cur, deadline=p.end, exit_day=st.exit_day)


def todos(
    steps: list[Step], outside: list[Promo], price: Decimal | None, old_price: Decimal | None, th: Thresholds,
    e: Econ, s: Settings, now: datetime, raise_state: RaiseState | None = None,
) -> list[Todo]:
    """Что сделать по плану, с акциями не по плану и с ценой без скидок — по сроку."""
    today = now.astimezone(MSK).date()
    out: list[Todo] = []
    plan_keys = {st.promo.key for st in steps}
    # правка 17.12: цикл кончился, когда вышла его последняя ступень (дошли до нижней границы или прошли все акции)
    cycle_end: dict[int, date] = {}
    for st in steps:
        if st.exit_day is not None:
            cycle_end[st.group] = max(cycle_end.get(st.group, st.exit_day), st.exit_day)
    usable = [st for st in steps if st.usable]
    guard, active = _guard(steps, price, today, now)

    # условие а): у товара есть идущие сегодня акции, и ни в одной маржа не ниже целевой
    live = [p for p in [*outside, *(st.promo for st in steps)]
            if p.participating and not p.ended(now) and p.active_on(today) and p.current_price is not None]
    cond_a = bool(live) and all((e.margin(p.current_price) or ZERO) < e.target_margin for p in live)

    for st in steps:
        p = st.promo
        if p.ended(now):
            continue
        end = cycle_end.get(st.group)
        after_cycle = p.participating and end is not None and end < today
        if after_cycle and p.current_price is not None and (e.margin(p.current_price) or ZERO) < e.target_margin:
            out.append(_deep(p, th, price, now, f"Цикл {st.group} закончился {day_text(end)}: все его ступени прошли."))
            continue
        # правка 17.12: уже в Ozon, а очередь не сейчас — не дешевле идущей ступени
        if p.participating and p.current_price is not None and p.key not in active and guard is not None \
                and p.current_price < guard:
            out.append(_hold(st, guard, today, now))
            continue
        if not st.usable or st.price is None:
            continue
        if not p.participating:
            deadline = st.enter_to or p.freeze or p.end
            later = st.send_from is not None and st.send_from > today
            best = p.start if not later and p.start is not None and p.start > now else None
            role = "якорь" if st.role == ANCHOR else "усиливающая"
            out.append(Todo(JOIN, p.key, f"Войти в «{p.title}» по {rub(st.price)}",
                            f"Ступень {st.position} цикла {st.group} ({role}); маржа {_pct(st.margin)}.",
                            price=st.price, deadline=deadline, best_before=best, enter_day=st.enter_day,
                            exit_day=st.exit_day,
                            enter_from=datetime.combine(st.send_from, time(), MSK) if later else None,
                            urgent=not later and (_soon(deadline, now) or _soon(best, now))))
        elif p.current_price is not None and abs(p.current_price - st.price) >= CENT:
            if st.price > p.current_price and p.frozen(now):
                continue  # поднять нельзя — предупреждение уже в ступени
            if p.key not in active and st.exit_day is not None and st.exit_day < today:
                continue  # очередь ступени прошла — её цену не трогаем (дешевле идущей — выше, «поднять до очереди»)
            # правка 17.12: снизить до цены ступени — в её день, раньше покупатель увидит её цену до очереди
            later = st.price < p.current_price and st.enter_day is not None and st.enter_day > today
            deadline = p.freeze if st.price > p.current_price and p.freeze else p.end
            why = f"Сейчас в акции {rub(p.current_price)}, по плану — {rub(st.price)}."
            if later:
                why += f" Её очередь — с {day_text(st.enter_day)}: раньше эта цена перебьёт идущую ступень."
            out.append(Todo(UPDATE, p.key, f"Изменить цену в «{p.title}» на {rub(st.price)}", why,
                            price=st.price, current=p.current_price, deadline=deadline,
                            enter_day=st.enter_day if later else None, exit_day=st.exit_day,
                            enter_from=datetime.combine(st.enter_day, time(), MSK) if later else None,
                            urgent=not later and _soon(deadline, now)))

    for p in outside:
        if p.key in plan_keys or not p.participating or p.ended(now) or p.current_price is None:
            continue
        if (e.margin(p.current_price) or ZERO) >= e.target_margin:
            continue
        overlaps = any(_overlap(p, st.promo, today) for st in usable)
        if not overlaps and not cond_a:
            continue
        why = (f"Товар в «{p.title}» по {rub(p.current_price)} — ниже якоря: покупатель видит эту цену."
               if overlaps else "Ни в одной идущей акции маржа не ниже целевой — цикл окончен.")
        out.append(_deep(p, th, price, now, why))

    if raising(price, th, s, raise_state):
        rest = raise_steps(price, old_price, th, s, raise_state)
        if rest:
            done = 0
            if raise_state is not None:  # сколько шагов уже сделано: от начала подъёма до нынешней цены
                done = max(len(raise_steps(raise_state.start_price, raise_state.start_old_price, th, s)) - len(rest), 0)
            nxt = rest[0]
            due = raise_state.last_at + timedelta(days=s.raise_every_days) if raise_state and raise_state.last_at \
                else None
            loss = price < th.breakeven
            why = (f"Без акций товар продаётся в минус: цена {rub(price)} ниже цены без убытка {rub(th.breakeven)}."
                   if loss else f"Цена без скидок {rub(price)} ниже нижней границы {rub(th.floor)}."
                   if price < th.floor else f"Идёт защитный подъём до {rub(raise_target(th, s))}.")
            old = f", зачёркнутую — до {rub(nxt.old_price)}" if nxt.old_price else ""
            out.append(Todo(RAISE, None, f"Поднять цену без скидок до {rub(nxt.price)}{old}",
                            f"{why} Плавно: +{_pct(s.raise_step_pct)} раз в {s.raise_every_days} дн. до "
                            f"{rub(raise_target(th, s))}.",
                            price=nxt.price, current=price, old_price=nxt.old_price, due_at=due, urgent=loss,
                            step_no=done + 1, steps_total=done + len(rest)))

    # 9.2b: в акциях с общей ценой дешёвая ступень снизила бы цену товара сразу во всех — такое не отправляем
    common = {p.key for p in [*outside, *(st.promo for st in steps)] if p.common_price}
    for t in out:
        t.locked = t.key in common and t.kind in SENDABLE

    # по дню, когда делать: вход — в день своей ступени (так список идёт по лесенке), подъём — в день шага, остальное — сейчас
    far = datetime.max.replace(tzinfo=UTC)
    out.sort(key=lambda t: (not t.sendable,
                            t.due_at or (datetime.combine(t.enter_day, time(), MSK) if t.enter_day else now),
                            t.deadline or far))
    return out


def _overlap(a: Promo, b: Promo, today: date) -> bool:
    (a0, a1), (b0, b1) = a.span(), b.span()
    return max(a0, b0, today) <= min(a1, b1)


def _soon(when: datetime | None, now: datetime) -> bool:
    return when is not None and now <= when <= now + URGENT


def _pct(v: Decimal | None) -> str:
    if v is None:
        return "—"
    return f"{Decimal(v).normalize():f}".replace(".", ",") + " %"


# ── основание плана: устарел ли (п. 8) ──
def basis(price: Decimal | None, old_price: Decimal | None, cost: Decimal | None, promos: list[Promo]) -> dict:
    """Данные, на которых построен план: изменились — план устарел."""
    def s(v) -> str | None:
        return None if v is None else str(_half(Decimal(v)))

    def t(v: datetime | None) -> str | None:
        return v.astimezone(UTC).isoformat() if v is not None else None

    return {
        "price": s(price), "old_price": s(old_price), "cost": s(cost),
        "promos": {p.key: {"title": p.title, "participating": p.participating, "price": s(p.current_price),
                           "max_price": s(p.max_price), "start": t(p.start), "end": t(p.end), "freeze": t(p.freeze)}
                   for p in promos},
    }


_FIELDS = (("participating", "участие"), ("price", "цена в акции"), ("max_price", "цена входа"), ("start", "начало"),
           ("end", "конец"), ("freeze", "заморозка"))


def diff(old: dict, new: dict) -> list[str]:
    """Что изменилось с сохранения плана — понятным текстом. Пусто — план актуален."""
    out = []
    for key, name in (("price", "Цена без скидок"), ("old_price", "Зачёркнутая цена"), ("cost", "Себестоимость")):
        if old.get(key) != new.get(key):
            out.append(f"{name}: было {_val(old.get(key))}, стало {_val(new.get(key))}.")
    was, now = old.get("promos") or {}, new.get("promos") or {}
    for key, before in was.items():
        after = now.get(key)
        title = before.get("title") or key
        if after is None:
            out.append(f"«{title}»: акции больше нет в Ozon.")
            continue
        for f, name in _FIELDS:
            if before.get(f) != after.get(f):
                out.append(f"«{title}», {name}: было {_val(before.get(f))}, стало {_val(after.get(f))}.")
    return out


def _val(v) -> str:
    if v is None:
        return "—"
    if v is True:
        return "участвует"
    if v is False:
        return "не участвует"
    if isinstance(v, str) and "T" in v:
        try:
            return f"{datetime.fromisoformat(v).astimezone(MSK):%d.%m.%Y %H:%M}"
        except ValueError:
            return v
    try:
        return rub(Decimal(v))
    except Exception:  # noqa: BLE001 — не число: как есть
        return str(v)

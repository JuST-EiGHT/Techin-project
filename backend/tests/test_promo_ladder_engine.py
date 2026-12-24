"""Лесенка акций (шаг 9.2): расчёт по эталонам docs/PROMO_LADDER.md, п. 10 — пороги товара, цены ступеней и какой
порог сработал, лента цены покупателя, «Что сделать», защитный подъём цены без скидок, основание плана."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D

from app.engine import promo_ladder as lad

MSK = lad.MSK
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=MSK)
S = lad.Settings(step_pct=D(3), hold_days=1)  # эталоны п. 10: шаг 3 %, ступени без очереди по дням (до правки 09.12)


def day(d: int, m: int = 12, end: bool = False) -> datetime:
    return datetime(2026, m, d, 23, 59, 59, tzinfo=MSK) if end else datetime(2026, m, d, tzinfo=MSK)


def promo(key, start, end, m, freeze=None, title=None, **kw) -> lad.Promo:
    return lad.Promo(key, title or key, day(*start), day(*end, end=True), day(*freeze) if freeze else None,
                     D(str(m)) if m is not None else None, **kw)


# ── эталон 1: α = 0,6, β = 300 ──
E1 = lad.Econ(D("0.6"), D(300), target_margin=D(20), low_margin=D(10))
G = promo("G", (25, 11), (31,), 780, title="Скидка на сток", participating=True, current_price=D(680),
          whole_stock=True)
A = promo("A", (3,), (9,), 800, freeze=(5,), title="Распродажа недели")
B = promo("B", (6,), (7,), 700, title="Скидка дня")
DD = promo("D", (10,), (20,), 760, freeze=(8,), title="Зимняя распродажа")
E = promo("E", (15,), (16,), 640, title="Скидка дня")
F = promo("F", (21,), (31,), 590, title="Финал года", whole_stock=True)
ALL1 = [G, A, B, DD, E, F]


def th1():
    return lad.thresholds(E1, S)


def steps1(promos=ALL1, choices=None, price=D(900)):
    th = th1()
    choices = choices if choices is not None else lad.recommend(promos, price, th, E1, S, NOW)
    return lad.plan(promos, choices, price, th, E1, S, NOW, on_hand=40)


def by_key(steps):
    return {st.promo.key: st for st in steps}


def test_thresholds_example1():
    th = th1()
    assert (th.breakeven, th.floor, th.floor_by, th.target, th.anchor) == (D("500.00"), D("600.00"), "margin",
                                                                           D("750.00"), D("772.50"))
    assert E1.margin(th.anchor) == D("21.17") and E1.profit(th.anchor) == D("163.50")


def test_recommendation_and_steps_example1():
    th = th1()
    choices = lad.recommend(ALL1, D(900), th, E1, S, NOW)
    # G — участвует (не по плану), F — ниже границы: в план не идут
    assert {c.key for c in choices} == {"A", "B", "D", "E"}
    st = by_key(steps1())
    assert [(k, st[k].group, st[k].role, st[k].position) for k in "ABDE"] == [
        ("A", 1, lad.ANCHOR, 1), ("B", 1, lad.BOOSTER, 2), ("D", 2, lad.ANCHOR, 1), ("E", 2, lad.BOOSTER, 2)]
    expect = {  # цена, какой порог сработал, маржа, прибыль, статус
        "A": (D("772.50"), lad.BY_ANCHOR, D("21.17"), D("163.50"), lad.OK),
        "B": (D(700), lad.BY_OZON, D("17.14"), D("120.00"), lad.BELOW_TARGET),
        "D": (D(760), lad.BY_OZON, D("20.53"), D("156.00"), lad.OK),
        "E": (D(640), lad.BY_OZON, D("13.13"), D("84.00"), lad.BELOW_TARGET),
    }
    for k, (price, by, margin, profit, status) in expect.items():
        assert (st[k].price, st[k].binding, st[k].margin, st[k].profit, st[k].status) == (price, by, margin, profit,
                                                                                         status), k
    assert st["B"].goal == D("749.32") and st["E"].goal == D("737.20")
    assert st["D"].warnings == []  # 760 ≥ целевой 750: пометки «ниже целевой» у якоря нет


def test_forbidden_below_floor_example1():
    st = by_key(steps1(choices=[lad.Choice("F")]))
    assert st["F"].status == lad.FORBIDDEN and st["F"].price == D(590)
    assert "ниже нижней границы 600" in st["F"].warnings[0]


def test_variants_example1():
    # B разрешала бы 760 → шаг 3 % от якоря: 749,32 (19,96 %)
    b760 = promo("B", (6,), (7,), 760)
    st = by_key(steps1([A, b760], [lad.Choice("A"), lad.Choice("B")]))
    assert (st["B"].price, st["B"].binding, st["B"].margin) == (D("749.32"), lad.BY_STEP, D("19.96"))
    # D разрешала бы 950 → цель якоря 772,50, цену без скидок не трогаем
    d950 = promo("D", (10,), (20,), 950, freeze=(8,))
    st = by_key(steps1([d950], [lad.Choice("D")]))
    assert (st["D"].price, st["D"].binding) == (D("772.50"), lad.BY_ANCHOR)


def test_todo_and_timeline_example1():
    th = th1()
    steps = steps1()
    outside = [G, F]
    todo = lad.todos(steps, outside, D(900), D(1200), th, E1, S, NOW)
    kinds = [(t.kind, t.key, t.price) for t in todo]
    assert (lad.UPDATE, "G", D("772.50")) in kinds  # G ниже якоря: Ozon разрешает 780 — поднять, не выходя
    joins = {t.key: t for t in todo if t.kind == lad.JOIN}
    assert set(joins) == {"A", "B", "D", "E"}
    assert joins["A"].deadline == day(5) and joins["D"].deadline == day(8)  # срок — заморозка, а не начало
    assert joins["B"].deadline == day(7, end=True) and joins["B"].best_before == day(6)
    assert not any(t.kind == lad.RAISE for t in todo)

    days = {d.day: d for d in lad.timeline(steps, todo, outside, D(900), th, NOW.date(), NOW)}
    expect = {1: "772.50", 2: "772.50", 3: "772.50", 6: "700", 7: "700", 8: "772.50", 10: "760", 15: "640",
              17: "760", 20: "760", 21: "772.50", 31: "772.50"}
    for d, price in expect.items():
        assert days[date(2026, 12, d)].price == D(price), d
    assert not any(d.below_floor or d.anchor_broken for d in days.values())
    assert max(days) == date(2026, 12, 31)


def test_whole_stock_profit_after_raise_example1():
    st = by_key(steps1([G], [lad.Choice("G")]))  # G в плане как якорь: 40 шт. × 163,50
    assert st["G"].price == D("772.50") and st["G"].whole_stock_profit == D("6540.00")


def test_outside_variants_example1():
    th = th1()
    steps = steps1()
    # G разрешала бы не выше 700 — поднять до целевой нельзя → выйти
    g700 = promo("G", (25, 11), (31,), 700, participating=True, current_price=D(680))
    todo = lad.todos(steps, [g700], D(900), D(1200), th, E1, S, NOW)
    assert [(t.kind, t.key) for t in todo if t.key == "G"] == [(lad.LEAVE, "G")]
    # G заморожена — ждать; на ленте якорь A не работает: покупатель видит 680
    g_frozen = promo("G", (25, 11), (31,), 780, freeze=(30, 11), participating=True, current_price=D(680))
    todo = lad.todos(steps, [g_frozen], D(900), D(1200), th, E1, S, NOW)
    wait = [t for t in todo if t.key == "G"]
    assert wait[0].kind == lad.WAIT and not wait[0].sendable and "680" in wait[0].reason
    days = {d.day: d for d in lad.timeline(steps, todo, [g_frozen], D(900), th, NOW.date(), NOW)}
    assert days[date(2026, 12, 3)].price == D(680) and days[date(2026, 12, 3)].anchor_broken
    # бустинг — только через кабинет
    g_boost = promo("G", (25, 11), (31,), 700, participating=True, current_price=D(680), boosting=True)
    todo = lad.todos(steps, [g_boost], D(900), D(1200), th, E1, S, NOW)
    assert [t.kind for t in todo if t.key == "G"] == [lad.CABINET]


def test_raise_schedule_example1():
    th = th1()
    assert lad.raise_target(th, S) == D(825)
    steps = lad.raise_steps(D(590), D(700), th, S)
    assert [st.price for st in steps] == [D(x) for x in (
        "607.70", "625.93", "644.71", "664.05", "683.97", "704.49", "725.62", "747.39", "769.81", "792.90", "816.69",
        "825.00")]
    assert [(i, st.old_price) for i, st in enumerate(steps) if st.old_price] == [(5, D(979))]
    todo = lad.todos([], [], D(590), D(700), th, E1, S, NOW)
    [raise_] = todo
    assert (raise_.kind, raise_.price, raise_.old_price, raise_.step_no, raise_.steps_total) == (
        lad.RAISE, D("607.70"), None, 1, 12)
    assert not raise_.urgent  # 590 ≥ без убытка 500: ниже границы, но не в минус
    assert lad.todos([], [], D(480), None, th, E1, S, NOW)[0].urgent


def test_raise_continues_and_waits_interval():
    th = th1()
    state = lad.RaiseState(D(590), D(700), NOW - timedelta(days=1))
    # цена уже выше границы (683,97), но подъём не дошёл до 825 — продолжаем; шаг 6 из 12 — с зачёркнутой
    [t] = lad.todos([], [], D("683.97"), D(700), th, E1, S, NOW, state)
    assert (t.price, t.old_price, t.step_no, t.steps_total) == (D("704.49"), D(979), 6, 12)
    assert t.due_at == NOW + timedelta(days=2) and not t.ready(NOW) and t.ready(NOW + timedelta(days=2))
    # дошли до цели — подъёма нет
    assert lad.todos([], [], D(825), D(979), th, E1, S, NOW, state) == []


# ── эталон 2: подшипник, α = 0,675, β = 1 000 ──
E2 = lad.Econ(D("0.675"), D(1000), target_margin=D(20), low_margin=D(10), cost_floor=D("1708.00"))  # 854 × 2
H = promo("H", (28, 11), (6,), 1900, freeze=(30, 11), title="Скидка недели", participating=True,
          current_price=D(1850))
A2 = promo("A", (5,), (15,), 2400, freeze=(10,), title="Распродажа недели")
B2 = promo("B", (8,), (9,), 2150, title="Скидка дня")
C2 = promo("C", (13,), (14,), 1950, freeze=(12,), title="Выходные со скидкой")
D2 = promo("D", (16,), (31,), 2700, freeze=(14,), title="Новогодняя распродажа")
E2p = promo("E", (20,), (21,), 1800, freeze=(19,), title="Скидка дня")
F2 = promo("F", (27,), (28,), 1700, title="Последний шанс")
ALL2 = [H, A2, B2, C2, D2, E2p, F2]
P2 = D(2600)


def test_thresholds_example2():
    th = lad.thresholds(E2, S)
    assert (th.breakeven, th.floor, th.target, th.anchor) == (D("1481.49"), D("1739.14"), D("2105.27"),
                                                             D("2168.43"))
    assert th.floor_by == "margin"  # себестоимость с НДС × 2 = 1 708 (до 18.12 — × 1,05 = 896,70) — ниже


def test_steps_example2_every_threshold():
    th = lad.thresholds(E2, S)
    plan_all = lad.plan(ALL2, [lad.Choice(k) for k in "ABCDEF"], P2, th, E2, S, NOW, on_hand=25)
    st = by_key(plan_all)
    expect = {  # группа, роль, цель, потолок, цена, сработал, маржа, прибыль, статус
        "A": (1, lad.ANCHOR, "2168.43", "2400", "2168.43", lad.BY_ANCHOR, "21.38", "463.69", lad.OK),
        "B": (1, lad.BOOSTER, "2103.37", "2150", "2103.37", lad.BY_STEP, "19.96", "419.77", lad.BELOW_TARGET),
        "C": (1, lad.BOOSTER, "2040.26", "1950", "1950", lad.BY_OZON, "16.22", "316.25", lad.BELOW_TARGET),
        "D": (2, lad.ANCHOR, "2168.43", "2599.99", "2168.43", lad.BY_ANCHOR, "21.38", "463.69", lad.OK),
        "E": (2, lad.BOOSTER, "2103.37", "1800", "1800", lad.BY_OZON, "11.94", "215.00", lad.BELOW_TARGET),
        "F": (2, lad.BOOSTER, "1746.00", "1700", "1700", lad.BY_OZON, "8.68", "147.50", lad.FORBIDDEN),
    }
    for k, (g, role, goal, upper, price, by, margin, profit, status) in expect.items():
        s = st[k]
        assert (s.group, s.role, s.goal, s.upper, s.price, s.binding, s.margin, s.profit, s.status) == (
            g, role, D(goal), D(upper), D(price), by, D(margin), D(profit), status), k
    assert st["A"].discount_pct == D("16.6")
    # рекомендация: те же группы, F — нет (ниже границы), H — участвует (не по плану)
    assert {c.key for c in lad.recommend(ALL2, P2, th, E2, S, NOW)} == {"A", "B", "C", "D", "E"}


def test_timeline_and_todo_example2():
    th = lad.thresholds(E2, S)
    steps = lad.plan(ALL2, lad.recommend(ALL2, P2, th, E2, S, NOW), P2, th, E2, S, NOW)
    todo = lad.todos(steps, [H, F2], P2, D(3500), th, E2, S, NOW)
    h = [t for t in todo if t.key == "H"]
    assert h[0].kind == lad.WAIT and h[0].deadline == day(6, end=True)  # заморожена: ждать до 06.12
    joins = {t.key: t.deadline for t in todo if t.kind == lad.JOIN}
    assert joins == {"A": day(10), "B": day(9, end=True), "C": day(12), "D": day(14), "E": day(19)}
    days = {d.day.day: d for d in lad.timeline(steps, todo, [H, F2], P2, th, NOW.date(), NOW)}
    expect = {1: "1850", 4: "1850", 5: "1850", 6: "1850", 7: "2168.43", 8: "2103.37", 9: "2103.37", 10: "2168.43",
              13: "1950", 15: "2168.43", 19: "2168.43", 20: "1800", 21: "1800", 22: "2168.43", 27: "2168.43",
              31: "2168.43"}
    for d, price in expect.items():
        assert days[d].price == D(price), d
    assert days[5].anchor_broken and days[6].anchor_broken and not days[7].anchor_broken
    segs = lad.segments(list(days.values()))
    assert (segs[0].start, segs[0].end, segs[0].price) == (date(2026, 12, 1), date(2026, 12, 4), D(1850))


def test_variants_example2():
    th = lad.thresholds(E2, S)
    d2050 = promo("D", (16,), (31,), 2050, freeze=(14,))
    st = by_key(lad.plan([d2050, E2p], [lad.Choice("D"), lad.Choice("E")], P2, th, E2, S, NOW))
    assert (st["D"].price, st["D"].binding, st["D"].margin, st["D"].status) == (D(2050), lad.BY_OZON, D("18.72"),
                                                                                lad.BELOW_TARGET)
    assert "Ниже целевой" in st["D"].warnings[0]
    assert (st["E"].goal, st["E"].price) == (D("1988.50"), D(1800))
    steps = lad.plan(ALL2, lad.recommend(ALL2, P2, th, E2, S, NOW), P2, th, E2, S, NOW)
    h2300 = promo("H", (28, 11), (6,), 2300, participating=True, current_price=D(1850))
    todo = lad.todos(steps, [h2300], P2, D(3500), th, E2, S, NOW)
    assert [(t.kind, t.price) for t in todo if t.key == "H"] == [(lad.UPDATE, D("2168.43"))]
    h2000 = promo("H", (28, 11), (6,), 2000, participating=True, current_price=D(1850))
    todo = lad.todos(steps, [h2000], P2, D(3500), th, E2, S, NOW)
    assert [t.kind for t in todo if t.key == "H"] == [lad.LEAVE]


def test_raise_schedule_example2():
    th = lad.thresholds(E2, S)
    assert lad.raise_target(th, S) == D(2316)
    steps = lad.raise_steps(D(1700), D(2000), th, S)
    assert [st.price for st in steps] == [D(x) for x in (
        "1751.00", "1803.53", "1857.64", "1913.37", "1970.77", "2029.89", "2090.79", "2153.51", "2218.12", "2284.66",
        "2316.00")]
    assert [(i, st.old_price) for i, st in enumerate(steps) if st.old_price] == [(5, D(2725))]


def test_owner_price_and_order():
    th = lad.thresholds(E2, S)
    # своя цена выше потолка Ozon — нельзя; своя цена не ниже предыдущей ступени — предупреждение
    st = by_key(lad.plan([A2, B2], [lad.Choice("A"), lad.Choice("B", price=D(2200))], P2, th, E2, S, NOW))
    assert st["B"].status == lad.FORBIDDEN and "выше потолка 2 150" in st["B"].warnings[0]
    st = by_key(lad.plan([A2, B2], [lad.Choice("A", price=D(2100)), lad.Choice("B", price=D(2120))], P2, th, E2, S,
                         NOW))
    assert st["B"].binding == lad.BY_OWNER and any("не ниже предыдущей" in w for w in st["B"].warnings)
    # своё место среди усиливающих: C раньше B — цена B считается от C
    st = by_key(lad.plan([A2, B2, C2], [lad.Choice("A"), lad.Choice("B", order=2), lad.Choice("C", order=1)], P2,
                         th, E2, S, NOW))
    assert (st["C"].position, st["C"].price, st["B"].position) == (2, D(1950), 3)
    assert st["B"].goal == D("1891.50") and st["B"].price == D("1891.50")


def test_frozen_candidate_and_ended():
    th = th1()
    late = NOW + timedelta(days=5)  # 06.12: A уже заморожена (05.12), товар не участвует — войти нельзя
    st = by_key(lad.plan([A, B], [lad.Choice("A"), lad.Choice("B")], D(900), th, E1, S, late))
    assert st["A"].status == lad.FROZEN and "войти в неё уже нельзя" in st["A"].warnings[0]
    assert st["B"].goal == D("772.50")  # B — следом за непригодным якорем: цель — цель якоря
    st = by_key(lad.plan([B], [lad.Choice("B")], D(900), th, E1, S, NOW + timedelta(days=10)))
    assert st["B"].status == lad.ENDED


def test_basis_diff():
    th = th1()
    before = lad.basis(D(900), D(1200), D(240), [A, B])
    a2 = promo("A", (3,), (9,), 790, freeze=(5,), title="Распродажа недели", participating=True,
               current_price=D("772.50"))
    after = lad.basis(D(900), D(1200), D(240), [a2, B])
    changes = lad.diff(before, after)
    assert any("«Распродажа недели», участие: было не участвует, стало участвует" in c for c in changes)
    assert any("цена входа: было 800 ₽, стало 790 ₽" in c for c in changes)
    assert lad.diff(before, lad.basis(D(900), D(1200), D(240), [A, B])) == []
    assert lad.diff(before, lad.basis(D(910), D(1200), D(240), [A])) == [
        "Цена без скидок: было 900 ₽, стало 910 ₽.", "«Скидка дня»: акции больше нет в Ozon."]
    assert th.anchor is not None


def test_settings_validation():
    assert S.error() is None
    assert lad.Settings(step_pct=D(0)).error() is not None
    assert lad.Settings(raise_step_pct=D(25)).error() is not None

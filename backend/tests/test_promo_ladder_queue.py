"""Лесенка акций по времени (правка владельца 09.12.2026, docs/PROMO_LADDER.md п. 4а, эталон 3).

Покупатель видит самую низкую цену из идущих акций, поэтому ступени входят по очереди: следующая — не раньше, чем
предыдущая продержится 3 дня (короче — если её акция кончится раньше); шаг между ступенями — от 1 до 3 %.
Без очереди все ступени, идущие внахлёст, складывались в одну цену — самую низкую."""
from datetime import date, datetime
from decimal import Decimal as D
from itertools import pairwise

from app.engine import promo_ladder as lad

MSK = lad.MSK
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=MSK)
S = lad.Settings()  # по умолчанию: шаг 1–3 %, ступень держится 3 дня
E3 = lad.Econ(D("0.6"), D(600), target_margin=D(20), low_margin=D(10))
PRICE = D(2000)


def at(d: int, m: int = 12, y: int = 2026, end: bool = False) -> datetime:
    return datetime(y, m, d, 23, 59, 59, tzinfo=MSK) if end else datetime(y, m, d, tzinfo=MSK)


def promo(key, title, start, end, m, **kw) -> lad.Promo:
    return lad.Promo(key, title, at(*start), at(*end, end=True), max_price=D(str(m)), **kw)


# эталон 3: акции товара владельца — длинный якорь и усиливающие внахлёст, одна — на один день
A = promo("A", "Эластичный бустинг", (20, 3), (31, 12, 2027), 1600)
B = promo("B", "Новогодний суперфбустинг", (10,), (12, 1, 2027), 1700)
C = promo("C", "Новогодний максимальный бустинг: усиление", (7,), (12, 1, 2027), 1650)
DD = promo("D", "12.12 — только один день!", (12,), (12,), 1600)
F = promo("F", "Новогодний максимальный бустинг", (7,), (12, 1, 2027), 1480)
G = promo("G", "Суперфбустинг с доп. скидками", (16,), (24,), 1470)
ALL = [A, B, C, DD, F, G]


# порядок владельца «по цене входа, якорь — A» (стрелками): A, B, C, «12.12», F, G
BY_PRICE = [lad.Choice(k, order=n) for n, k in enumerate("ABCDFG", start=1)]


def th():
    return lad.thresholds(E3, S)


def plan(choices, promos=ALL, s=S):
    t = lad.thresholds(E3, s)
    return lad.plan(promos, choices, PRICE, t, E3, s, NOW)


def by_key(steps):
    return {st.promo.key: st for st in steps}


def test_thresholds_example3():
    t = th()
    assert (t.breakeven, t.floor, t.target, t.anchor) == (D(1000), D(1200), D(1500), D(1545))


def test_queue_by_price_order_short_promo_does_not_fit():
    """Свой порядок владельца по цене входа: «12.12» дойдёт очередь только 18.12 — акция уже кончилась, не помещается."""
    st = by_key(plan(BY_PRICE))
    assert [(k, st[k].position, st[k].price, st[k].enter_day) for k in "ABCFG"] == [
        ("A", 1, D("1545.00"), date(2026, 12, 9)),
        ("B", 2, D("1529.55"), date(2026, 12, 12)),  # акция с 10.12, но якорь держится 09–11.12
        ("C", 3, D("1514.25"), date(2026, 12, 15)),
        ("F", 5, D("1480.00"), date(2026, 12, 18)),  # потолок Ozon 1 480 — перепад 34,25 ₽ (2,26 %), меньше 3 %
        ("G", 6, D("1465.20"), date(2026, 12, 21)),
    ]
    assert st["D"].status == lad.NO_FIT and st["D"].enter_day is None
    assert "Не помещается в лесенку: очередь этой ступени — с 18.12" in st["D"].warnings[0]
    assert "до 12.12 23:59" in st["D"].warnings[0]
    # вход в B — не раньше дня ступени: акция уже идёт, раньше войти — сразу опустить цену покупателя
    assert (st["B"].send_from, st["B"].hold_until) == (date(2026, 12, 12), date(2026, 12, 15))
    assert st["G"].hold_until == date(2026, 12, 24)  # 3 дня


def test_recommend_moves_short_promo_earlier():
    """Правка 17.12: якорь — самая дорогая по цене входа из идущих в начале (09.12 идут A 1 600 и C 1 650 — якорь C;
    B 1 700 начнётся 10.12); «12.12» — сразу после якоря, иначе пропадёт; так в лесенку входят все шесть ступеней."""
    t = th()
    choices = lad.recommend(ALL, PRICE, t, E3, S, NOW)
    st = lad.plan(ALL, choices, PRICE, t, E3, S, NOW)
    assert [(s.promo.key, s.position, s.price, s.enter_day, s.send_from, s.hold_until) for s in st] == [
        ("C", 1, D("1545.00"), date(2026, 12, 9), date(2026, 12, 9), date(2026, 12, 12)),
        ("D", 2, D("1529.55"), date(2026, 12, 12), date(2026, 12, 9), date(2026, 12, 13)),  # начнётся сама 12.12
        ("B", 3, D("1514.25"), date(2026, 12, 13), date(2026, 12, 13), date(2026, 12, 16)),
        ("A", 4, D("1499.10"), date(2026, 12, 16), date(2026, 12, 16), date(2026, 12, 19)),
        ("F", 5, D("1480.00"), date(2026, 12, 19), date(2026, 12, 19), date(2026, 12, 22)),
        ("G", 6, D("1465.20"), date(2026, 12, 22), date(2026, 12, 22), date(2026, 12, 25)),
    ]
    assert all(s.usable and s.warnings == [] for s in st)
    assert [E3.margin(s.price) for s in st] == [D("21.17"), D("20.77"), D("20.38"), D("19.98"), D("19.46"),
                                                D("19.05")]

    todo = lad.todos(st, [], PRICE, None, t, E3, S, NOW)
    # «Что сделать» — по дню ступени, а не по крайнему сроку: список идёт по лесенке
    assert [(x.key, x.enter_day, x.ready(NOW)) for x in todo] == [
        ("C", date(2026, 12, 9), True), ("D", date(2026, 12, 12), True), ("B", date(2026, 12, 13), False),
        ("A", date(2026, 12, 16), False), ("F", date(2026, 12, 19), False), ("G", date(2026, 12, 22), False)]
    d = todo[1]
    assert d.enter_from is None and d.best_before == at(12) and d.deadline == at(12, end=True)
    b = todo[2]
    assert b.enter_from == at(13) and not b.urgent and b.deadline == at(12, 1, 2027, end=True)

    # цена покупателя по дням: каждая ступень — свои дни, цена идёт вниз
    days = lad.timeline(st, todo, [], PRICE, t, NOW.date(), NOW)
    seen = lad.visible(days)
    assert seen["C"] == [(date(2026, 12, 9), date(2026, 12, 11))]
    assert seen["D"] == [(date(2026, 12, 12), date(2026, 12, 12))]
    assert seen["B"] == [(date(2026, 12, 13), date(2026, 12, 15))]
    assert seen["A"][0] == (date(2026, 12, 16), date(2026, 12, 18))
    assert seen["F"] == [(date(2026, 12, 19), date(2026, 12, 21)), (date(2026, 12, 25), date(2027, 1, 12))]
    assert seen["G"] == [(date(2026, 12, 22), date(2026, 12, 24))]
    assert seen["A"][1][0] == date(2027, 1, 13)  # новогодние кончились — снова «Эластичный» (идёт дольше всех)
    prices = [x.price for x in days[:16]]
    assert prices == sorted(prices, reverse=True)  # 09–24.12 цена только снижается


def test_without_queue_ladder_collapses():
    """Почему нужна очередь: при «1 дне» усиливающие, уже идущие с 07.12, на следующий же день опускают цену."""
    one = lad.Settings(hold_days=1)
    st = by_key(plan([lad.Choice(p.key) for p in ALL], s=one))
    assert [st[k].enter_day for k in "CBA"] == [date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11)]


def test_owner_order_and_participating_since():
    """Своя очередь владельца: «12.12» поставлена второй — помещается. Ступень, в которой товар уже участвует, держится
    от дня входа (по данным сервиса), а не от сегодня."""
    st = by_key(plan([lad.Choice("A"), lad.Choice("D", order=1), lad.Choice("B", order=2)], promos=[A, DD, B]))
    assert (st["D"].status, st["D"].enter_day, st["B"].enter_day) == (lad.OK, date(2026, 12, 12), date(2026, 12, 13))

    a_in = promo("A", "Эластичный бустинг", (20, 3), (31, 12, 2027), 1600, participating=True,
                 current_price=D(1545), since=at(5))
    st = by_key(plan([lad.Choice("A"), lad.Choice("B")], promos=[a_in, B]))
    # в якоре с 05.12 — уже продержался, B — с начала своей акции 10.12, вход можно отправить заранее
    assert (st["A"].hold_until, st["B"].enter_day, st["B"].send_from) == (
        date(2026, 12, 8), date(2026, 12, 10), date(2026, 12, 9))


def test_step_range_warnings():
    """Шаг — от 1 до 3 %: Ozon требует ниже — предупреждение с перепадом в рублях и процентах; своя цена — тоже."""
    low = promo("B", "Новогодний суперфбустинг", (10,), (12, 1, 2027), 1450)
    st = by_key(plan([lad.Choice("A"), lad.Choice("B")], promos=[A, low]))
    assert st["B"].price == D(1450) and st["B"].binding == lad.BY_OZON and st["B"].usable
    assert st["B"].warnings == [
        "Перепад с предыдущей ступени — 95 ₽ (6,15 %), больше шага 3 %: Ozon разрешает в этой акции не выше 1 450 ₽."
    ]
    st = by_key(plan([lad.Choice("A"), lad.Choice("B", price=D(1400))], promos=[A, B]))
    assert "так задана своя цена" in st["B"].warnings[0]
    st = by_key(plan([lad.Choice("A"), lad.Choice("B", price=D(1520))], promos=[A, B]))
    assert st["B"].warnings == []  # 25 ₽ (1,6 %) — в пределах шага


def test_settings_check():
    assert lad.Settings().error() is None
    assert lad.Settings(step_pct=D(3), step_max_pct=D(2)).error() is not None
    assert lad.Settings(hold_days=0).error() is not None
    assert lad.Settings(hold_days=31).error() is not None


def test_step_done_in_ozon_is_kept_and_plan_prices_hold():
    """Правка 10.12: ступень, в которую вошли сами в кабинете Ozon, — выполнена по цене в Ozon; не сделанные ступени
    держат цены сохранённого плана, пока те допустимы; автодобавление Ozon — не «сделано», цена по плану."""
    from dataclasses import replace
    abc = [lad.Choice(k, order=n) for n, k in enumerate("ABC", start=1)]
    base = by_key(plan(abc))
    assert [base[k].price for k in "ABC"] == [D(1545), D("1529.55"), D("1514.25")]
    # вошли в A в кабинете по 1 540 — A сделана по 1 540; B и C держат цены плана (ниже 1 540 — допустимы)
    a_done = replace(A, participating=True, manual=True, current_price=D(1540), since=at(9))
    planned = {k: base[k].price for k in "ABC"}
    st = by_key(lad.plan([a_done, B, C], abc, PRICE, th(), E3, S, NOW, planned=planned))
    assert (st["A"].price, st["A"].binding) == (D(1540), lad.BY_DONE)
    assert [(st[k].price, st[k].binding) for k in "BC"] == [(D("1529.55"), lad.BY_PLAN), (D("1514.25"), lad.BY_PLAN)]
    # без сохранённого плана (пересчёт) — от цены в Ozon: 1 540 × 0,99
    fresh = by_key(lad.plan([a_done, B, C], abc, PRICE, th(), E3, S, NOW))
    assert fresh["B"].price == D("1524.60")
    # в кабинете поставили B дороже A — сделано, но предупреждение: лесенки здесь не получится
    b_high = replace(B, participating=True, manual=True, current_price=D(1560), since=at(9))
    st = by_key(lad.plan([A, b_high], abc[:2], PRICE, th(), E3, S, NOW, planned=planned))
    assert st["B"].binding == lad.BY_DONE and any("не ниже предыдущей ступени" in w for w in st["B"].warnings)
    # Ozon сам добавил в A по 1 540 (manual=False) — не «сделано»: цена ступени по плану, сервис предложит изменить
    a_auto = replace(A, participating=True, manual=False, current_price=D(1540), since=at(9))
    st = by_key(lad.plan([a_auto, B], abc[:2], PRICE, th(), E3, S, NOW, planned=planned))
    assert st["A"].price == D(1545) and st["A"].binding != lad.BY_DONE


def test_drop_reason_for_kept_plan_price():
    """Цена ступени из сохранённого плана: причина перепада — та же, что задала её (здесь потолок Ozon)."""
    low = promo("L", "Глубокая", (10,), (20,), 1450)
    planned = {"A": D(1545), "L": D(1450)}
    st = by_key(lad.plan([A, low], [lad.Choice("A"), lad.Choice("L")], PRICE, th(), E3, S, NOW, planned=planned))
    assert st["L"].binding == lad.BY_PLAN
    assert st["L"].warnings == [
        "Перепад с предыдущей ступени — 95 ₽ (6,15 %), больше шага 3 %: Ozon разрешает в этой акции не выше 1 450 ₽."
    ]


def test_one_day_promo_ending_at_midnight():
    """Правка 10.12: Ozon заканчивает однодневную акцию в 00:00 следующего дня. Её день — 12.12, а не 13.12:
    якорь с 10.12 держится до 13.12 — «12.12» не помещается (раньше сервис предлагал «войти с 13.12 по 13.12, 00:00»)."""
    now = datetime(2026, 12, 10, 12, 0, tzinfo=MSK)
    one = lad.Promo("D", "12.12 — только один день!", at(12), at(13), max_price=D(1600))
    assert one.end_day == date(2026, 12, 12)
    assert lad.Promo("X", "x", at(12), at(12, end=True), max_price=D(1600)).end_day == date(2026, 12, 12)
    st = by_key(lad.plan([A, one], [lad.Choice("A"), lad.Choice("D")], PRICE, th(), E3, S, now))
    assert st["A"].enter_day == date(2026, 12, 10)
    d = st["D"]
    assert d.status == lad.NO_FIT and d.enter_day is None and d.enter_to is None
    assert any("Не помещается" in w and "с 13.12" in w for w in d.warnings), d.warnings


# --- правка 10.12.2026: только «войти» и «выйти», окна без наложения, свои дни у ступени ---


def test_exit_day_windows_do_not_overlap():
    """«Выйти» — накануне входа следующей ступени; последняя — до конца своей акции."""
    t = th()
    steps = lad.plan(ALL, lad.recommend(ALL, PRICE, t, E3, S, NOW), PRICE, t, E3, S, NOW)
    queued = [s for s in steps if s.enter_day]
    assert [(s.promo.key, s.enter_day, s.exit_day) for s in queued] == [
        ("C", date(2026, 12, 9), date(2026, 12, 11)),
        ("D", date(2026, 12, 12), date(2026, 12, 12)),
        ("B", date(2026, 12, 13), date(2026, 12, 15)),
        ("A", date(2026, 12, 16), date(2026, 12, 18)),
        ("F", date(2026, 12, 19), date(2026, 12, 21)),
        ("G", date(2026, 12, 22), date(2026, 12, 24)),  # последняя — до конца «Суперфбустинга» 24.12
    ]
    for a, b in pairwise(queued):  # окна идут друг за другом, без наложения
        assert a.exit_day < b.enter_day and (b.enter_day - a.exit_day).days == 1


def test_own_days_move_next_steps():
    """Свой срок ступени: B держится 5 дней — следующие сдвигаются; меньше настройки — тоже можно."""
    t = th()
    base = lad.recommend(ALL, PRICE, t, E3, S, NOW)
    ch = [lad.Choice(c.key, c.order, c.price, {"B": 5, "C": 1}.get(c.key)) for c in base]
    st = by_key(lad.plan(ALL, ch, PRICE, t, E3, S, NOW))
    # якорь C — 1 день, но «12.12» начнётся только 12.12: C остаётся ценой покупателя до 11.12 — без разрыва
    assert (st["C"].enter_day, st["C"].exit_day, st["C"].days) == (date(2026, 12, 9), date(2026, 12, 11), 1)
    assert (st["D"].enter_day, st["B"].enter_day, st["B"].exit_day) == (
        date(2026, 12, 12), date(2026, 12, 13), date(2026, 12, 17))
    assert st["A"].enter_day == date(2026, 12, 18)
    assert not any(st[k].warnings for k in "CB")


def test_own_days_capped_by_ozon_dates():
    """Больше дат акции Ozon не получится: ступень кончается с акцией — с предупреждением."""
    t = th()
    base = lad.recommend(ALL, PRICE, t, E3, S, NOW)
    ch = [lad.Choice(c.key, c.order, c.price, 10 if c.key == "G" else None) for c in base]
    g = by_key(lad.plan(ALL, ch, PRICE, t, E3, S, NOW))["G"]
    assert g.exit_day == date(2026, 12, 24) and g.days == 10
    assert "Ozon проводит акцию до 24.12 — ступень продержится 3 дн., а не 10." in g.warnings


def test_shorter_days_let_short_promo_fit():
    """«12.12» по порядку цен не помещается; ступени перед ней по 1 дню — помещается."""
    assert by_key(plan(BY_PRICE))["D"].status == lad.NO_FIT
    short = [lad.Choice(c.key, c.order, days=1 if c.key in "ABC" else None) for c in BY_PRICE]
    st = by_key(plan(short))
    assert st["D"].status != lad.NO_FIT and st["D"].enter_day == date(2026, 12, 12)
    assert (st["C"].enter_day, st["C"].exit_day) == (date(2026, 12, 11), date(2026, 12, 11))

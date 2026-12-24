"""Лесенка: якорь по цене, ступени — цепочкой во времени (правка владельца 17.12.2026, docs/PROMO_LADDER.md § 17).

Якорь — самая дорогая по цене входа акция из идущих в начале; следующая ступень — самая дорогая из доступных в день её
очереди (кончится раньше следующего дня очереди — первой). Цикл кончается, когда следующая ступень ушла бы ниже нижней
границы (с неё — новый цикл, цена снова от цели якоря), или когда прошли все акции. Раньше якорем была акция, внутри
дат которой лежат остальные, — длинный «Эластичный бустинг» без скидки стоял первым, и поднять другую выше было нельзя."""
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D
from types import SimpleNamespace

from app.engine import promo_ladder as lad
from app.services import promo_ladder as svc
from tests.test_promo_ladder_queue import ALL, E3, NOW, PRICE, S, at, by_key, promo

MSK = lad.MSK


def th():
    return lad.thresholds(E3, S)


def run(promos, choices, now=NOW):
    t = th()
    steps = lad.plan(promos, choices, PRICE, t, E3, S, now)
    return steps, lad.todos(steps, [], PRICE, None, t, E3, S, now)


def ordered(*keys):
    return [lad.Choice(k, order=n) for n, k in enumerate(keys, start=1)]


def test_anchor_is_priciest_running_promo():
    """Товар владельца 6007 (снимок 17.12): «Эластичный бустинг» идёт с марта по 1 834 ₽, «Новогодний супербустинг» —
    с 10.12 по 1 881 ₽. Якорь — «Новогодний» (дороже), «Эластичный» — ступенью; стрелками владелец может поставить его
    первым."""
    now = datetime(2026, 12, 17, 23, 0, tzinfo=MSK)
    elastic = lad.Promo("E", "Эластичный бустинг", at(20, 3), at(31, 12, 2027, end=True), max_price=D(1834))
    new_year = lad.Promo("N", "Новогодний супербустинг", at(10), at(12, 1, 2027, end=True), max_price=D(1881))
    steps, _ = run([elastic, new_year], [lad.Choice("E"), lad.Choice("N")], now)
    assert [(s.promo.key, s.role) for s in steps] == [("N", lad.ANCHOR), ("E", lad.BOOSTER)]
    steps, _ = run([elastic, new_year], ordered("E", "N"), now)
    assert [(s.promo.key, s.role) for s in steps] == [("E", lad.ANCHOR), ("N", lad.BOOSTER)]


def test_next_step_waits_for_its_promo_and_gap_is_warned():
    """Ступень должна быть доступна в день очереди: начнётся позже — ждём её начала. Предыдущая кончится раньше, а якорь
    ещё идёт — разрыв внутри цикла, предупреждение с датами. Прошли все акции цикла — новый цикл, без предупреждений."""
    x = promo("X", "Длинная", (9,), (31,), 1600)
    y = promo("Y", "Распродажа", (9,), (12,), 1590)
    z = promo("Z", "Новогодняя", (20,), (31,), 1580)
    st = by_key(run([x, y, z], ordered("X", "Y", "Z"))[0])
    assert [(st[k].group, st[k].enter_day, st[k].exit_day) for k in "XYZ"] == [
        (1, date(2026, 12, 9), date(2026, 12, 11)), (1, date(2026, 12, 12), date(2026, 12, 12)),
        (1, date(2026, 12, 20), date(2026, 12, 31))]
    assert st["Z"].warnings == [("Разрыв: «Распродажа» идёт до 12.12, а эта ступень — с 20.12; с 13.12 по 19.12 цены "
                                 "ступени нет — покупатель увидит цену без скидок или другой акции.")]
    # без длинной: к 20.12 все акции цикла прошли — «Новогодняя» начинает новый цикл от цели якоря
    st = by_key(run([y, z], ordered("Y", "Z"))[0])
    assert (st["Z"].group, st["Z"].role, st["Z"].price, st["Z"].warnings) == (2, lad.ANCHOR, D(1545), [])
    # владелец поставил позднюю акцию якорем — ранняя не дождётся очереди: «не помещается»
    st = by_key(run([y, z], ordered("Z", "Y"))[0])
    assert st["Z"].enter_day == date(2026, 12, 20) and st["Y"].status == lad.NO_FIT


def test_cycle_ends_at_floor_and_next_cycle_starts_from_anchor_goal():
    """Граница 1 200 ₽: после ступени 1 210 ₽ следующая (1 197,90) ушла бы ниже — с неё новый цикл по цели якоря 1 545 ₽;
    в его день ступени прошлого цикла, что ещё идут, — поднять или выйти; цикл кончился — «Выйти» из дешёвой."""
    p1, p2, p3 = (promo(k, k, (9,), (31, 1, 2027), mx) for k, mx in (("P1", 1545), ("P2", 1210), ("P3", 1600)))
    steps, _ = run([p1, p2, p3], ordered("P1", "P2", "P3"))
    assert [(s.promo.key, s.group, s.role, s.price, s.enter_day) for s in steps] == [
        ("P1", 1, lad.ANCHOR, D(1545), date(2026, 12, 9)),
        ("P2", 1, lad.BOOSTER, D(1210), date(2026, 12, 12)),
        ("P3", 2, lad.ANCHOR, D(1545), date(2026, 12, 15)),
    ]
    assert steps[2].warnings[-1].startswith("Новый цикл 2: прошлый дошёл до нижней границы")
    assert "ещё идут: «P2» (до 31.01, 1 210 ₽) —" in steps[2].warnings[-1]  # P1 по 1 545 ₽ — не дешевле якоря
    # 16.12: P1 и P2 в Ozon, цикл 1 кончился 15.12 — P2 по 1 210 ₽ (до целевой не поднять) — выйти
    in1 = replace(p1, participating=True, manual=True, current_price=D(1545), since=at(9))
    in2 = replace(p2, participating=True, manual=True, current_price=D(1210), since=at(12))
    _, todo = run([in1, in2, p3], ordered("P1", "P2", "P3"), now=datetime(2026, 12, 16, 12, tzinfo=MSK))
    assert [(t.kind, t.key) for t in todo] == [(lad.JOIN, "P3"), (lad.LEAVE, "P2")]
    assert todo[1].reason.startswith("Цикл 1 закончился 15.12: все его ступени прошли.")


def test_cheaper_promo_first_gets_hint():
    """Владелец поставил первой акцию, где Ozon разрешает только 1 480 ₽, а вторая разрешает 1 700 ₽ — подсказка."""
    low, high = promo("L", "Дешёвая", (9,), (31,), 1480), promo("H", "Дорогая", (9,), (31,), 1700)
    st = by_key(run([low, high], ordered("L", "H"))[0])
    assert st["H"].price == D("1465.20")
    assert "поставьте эту акцию раньше, и лесенка начнётся выше" in st["H"].warnings[-1]
    assert by_key(run([low, high], [lad.Choice("L"), lad.Choice("H")])[0])["H"].role == lad.ANCHOR  # без порядка


def test_saved_order_does_not_reshuffle_later():
    """Порядок по умолчанию считается от сегодняшнего дня; предложение и сохранённый план хранят его явно — назавтра
    лесенка не перестраивается (13.12 без порядка якорем стала бы B, она уже идёт и дороже)."""
    choices = lad.recommend(ALL, PRICE, th(), E3, S, NOW)
    assert all(c.order for c in choices)
    later = datetime(2026, 12, 13, 12, tzinfo=MSK)
    kept = [s.promo.key for s in lad.plan(ALL, choices, PRICE, th(), E3, S, later)]
    assert kept == ["C", "D", "B", "A", "F", "G"]
    auto = [s.promo.key for s in lad.plan(ALL, [lad.Choice(c.key) for c in choices], PRICE, th(), E3, S, later)]
    assert auto[0] == "B"


def test_old_saved_plan_without_anchor_place_is_reordered():
    """План, сохранённый до правки: место было только у усиливающих — такой план считается заново, по цене."""
    def row(key, order):
        return SimpleNamespace(promotion_id=key, owner_order=order, owner_price=None, owner_days=None)
    old = SimpleNamespace(saved_steps=[row("A", None), row("B", 1), row("C", 2)])
    assert [c.order for c in svc.saved_choices(old)] == [None, None, None]
    new = SimpleNamespace(saved_steps=[row("A", 2), row("B", 1), row("C", 3)])
    assert [c.order for c in svc.saved_choices(new)] == [2, 1, 3]


def test_permanent_promo_does_not_hold_cycle_open():
    """Правка 17.12: «Эластичный бустинг» идёт без конца — он не держит цикл: сезонные акции прошли — новый цикл от цели
    якоря; эластичный ещё идёт дешевле нового якоря — у якоря напоминание поднять в нём цену."""
    elastic = promo("E", "Эластичный бустинг", (20, 3), (31, 12, 2027), 1500)
    assert elastic.permanent and not promo("X", "x", (9,), (12, 1, 2027), 1500).permanent
    sale = promo("X", "Распродажа", (9,), (12,), 1540)
    new_year = promo("Y", "Новогодняя", (20,), (31,), 1590)
    st = by_key(run([elastic, sale, new_year], ordered("E", "X", "Y"))[0])
    assert [(st[k].group, st[k].role, st[k].price) for k in "EXY"] == [
        (1, lad.ANCHOR, D(1500)), (1, lad.BOOSTER, D("1485.00")), (2, lad.ANCHOR, D(1545))]
    assert st["Y"].new_cycle == "time"
    assert st["Y"].warnings[-1] == (
        "Новый цикл 2: сезонные акции прошлого цикла закончились — цена снова от цели якоря. В день входа поднимите цену "
        "или выйдите из ступеней прошлого цикла, которые ещё идут: «Эластичный бустинг» (постоянная, 1 500 ₽) — иначе "
        "покупатель увидит их цену. Сервис напомнит.")

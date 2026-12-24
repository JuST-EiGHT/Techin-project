"""Лесенка: ступени, которые уже в Ozon (правка владельца 17.12.2026, docs/PROMO_LADDER.md § 16).

Эталон — товар владельца 6001-2RS.CM.SRL.NAC.TH по ответу сервера 17.12: пять акций, во всех — 1 230 ₽, цена без
скидок 1 215 ₽; в Ozon ступени вошли не по порядку («Новогодний» 03.12, «усиление» 07.12, якорь 10.12). Раньше даты
таких ступеней брались только из Ozon, и дни с порядком их не двигали («выйти: 10.12» у якоря при 7 днях)."""
from datetime import date, datetime
from decimal import Decimal as D

from app.engine import promo_ladder as lad

MSK = lad.MSK
NOW = datetime(2026, 12, 17, 17, 17, tzinfo=MSK)
TODAY = NOW.date()
PRICE = D(1215)
E = lad.Econ(D("0.3993"), D("332.59"), target_margin=D(10), low_margin=D(3))
S = lad.Settings()


def at(y, m, d, end=False):
    return datetime(y, m, d, 23, 59, 59, tzinfo=MSK) if end else datetime(y, m, d, tzinfo=MSK)


def promo(key, title, start, end, mx, since, cur=1230, **kw):
    return lad.Promo(key, title, at(*start), at(*end, end=True), max_price=D(mx), participating=True,
                     current_price=D(cur), manual=True, whole_stock=True, boosting=True,
                     since=datetime(2026, 12, since, 12, tzinfo=MSK), **kw)


A = promo("A", "Эластичный бустинг", (2025, 3, 20), (2027, 12, 31), 1245, 10)
B = promo("B", "Новогодний максимальный бустинг", (2026, 12, 3), (2027, 1, 12), 1265, 3)
C = promo("C", "Новогодний максимальный бустинг: усиление", (2026, 12, 7), (2027, 1, 12), 1265, 7)
G = promo("G", "Новогодний супербустинг", (2026, 12, 10), (2027, 1, 12), 1252, 10)
F = promo("F", "Супербустинг с дополнительными скидками", (2026, 12, 16), (2026, 12, 21), 1265, 16)
ALL = [A, B, C, G, F]
# план версии 3 — в порядке ступеней (правка 17.12: место — во всей цепочке, якорь — первое)
PLAN3 = [lad.Choice("A", order=1, price=D(1230), days=7), lad.Choice("B", order=2, price=D(1215)),
         lad.Choice("C", order=3, price=D(1205)), lad.Choice("F", order=4), lad.Choice("G", order=5)]


def build(choices, promos=ALL, price=PRICE):
    th = lad.thresholds(E, S)
    steps = lad.plan(promos, choices, price, th, E, S, NOW, on_hand=20)
    todo = lad.todos(steps, [], price, D(2427), th, E, S, NOW)
    return steps, todo, th


def dates(steps):
    return {s.promo.key: (s.in_ozon_from, s.enter_day, s.exit_day, s.status) for s in steps}


def test_in_ozon_steps_queue_by_days_and_order():
    """План версии 3: день входа — факт, очередь и «выйти» — по дням и порядку; окна идут друг за другом."""
    steps, _, _ = build(PLAN3)
    d = dates(steps)
    assert d["A"] == (date(2026, 12, 10), date(2026, 12, 10), date(2026, 12, 16), lad.FORBIDDEN)  # 7 дней — до 16.12
    assert d["B"][:3] == (date(2026, 12, 3), date(2026, 12, 17), date(2026, 12, 19))  # в Ozon с 03.12, очередь — 17.12
    assert d["C"][:3] == (date(2026, 12, 7), date(2026, 12, 20), date(2026, 12, 22))
    assert d["F"] == (date(2026, 12, 16), None, None, lad.NO_FIT)  # очередь с 23.12, а акция — до 21.12
    assert "очередь этой ступени — с 23.12, а акция идёт до 21.12" in next(s for s in steps if s.promo.key == "F").warnings[-1]
    assert d["G"][:3] == (date(2026, 12, 10), date(2026, 12, 23), date(2027, 1, 12))


def test_days_and_order_move_in_ozon_steps():
    """Якорь 3 дня — всё сдвигается раньше; «усиление» поставлено раньше «Новогоднего» — его очередь 17.12."""
    short = dates(build([lad.Choice("A", order=1, price=D(1230), days=3), *PLAN3[1:]])[0])
    assert short["A"][2] == date(2026, 12, 12) and short["B"][1] == date(2026, 12, 13)
    assert short["F"][1:3] == (date(2026, 12, 19), date(2026, 12, 21))  # теперь помещается
    swapped = dates(build([PLAN3[0], lad.Choice("B", order=3, price=D(1215)), lad.Choice("C", order=2, price=D(1205)),
                           *PLAN3[3:]])[0])
    assert swapped["C"][1:3] == (date(2026, 12, 17), date(2026, 12, 19))
    assert swapped["B"][1:3] == (date(2026, 12, 20), date(2026, 12, 22))


def test_lowering_in_ozon_step_waits_for_its_turn():
    """Снизить «усиление» до 1 205 ₽ — с 20.12: раньше эта цена перебьёт идущую ступень (раньше было «сейчас»)."""
    _, todo, _ = build(PLAN3)
    assert [(t.kind, t.key, t.price) for t in todo] == [(lad.UPDATE, "C", D(1205))]
    t = todo[0]
    assert t.enter_day == date(2026, 12, 20) and t.exit_day == date(2026, 12, 22) and not t.ready(NOW)
    assert "Её очередь — с 20.12" in t.reason
    # якорь 3 дня — очередь «усиления» уже идёт: снизить сейчас
    _, todo, _ = build([lad.Choice("A", order=1, price=D(1230), days=3), *PLAN3[1:]])
    assert todo[0].key == "C" and todo[0].ready(NOW) and todo[0].enter_from is None


def test_in_ozon_cheaper_than_active_step_is_raised_until_its_turn():
    """Ступень в Ozon по 1 150 ₽, а её очередь — 20.12: покупатель видит её цену раньше времени — поднять до цены идущей
    ступени (1 214,99 ₽: не выше цены без скидок), в свой день — цена ступени."""
    cheap = promo("C", C.title, (2026, 12, 7), (2027, 1, 12), 1265, 7, cur=1150)
    steps, todo, th = build([lad.Choice("A", order=1, days=7), lad.Choice("B", order=2), lad.Choice("C", order=3)],
                            promos=[A, B, cheap], price=D(1300))
    hold = next(t for t in todo if t.key == "C")
    assert hold.kind == lad.UPDATE and hold.hold and hold.ready(NOW)
    b = next(s for s in steps if s.promo.key == "B")
    assert b.enter_day <= TODAY <= b.exit_day and hold.price == b.price  # цена идущей ступени
    assert "дешевле идущей ступени" in hold.reason and "её очередь — с 20.12" in hold.reason
    # лента: до 20.12 — поднятая цена, с 20.12 — цена ступени «усиления»
    days = {d.day: d for d in lad.timeline(steps, todo, [], D(1300), th, TODAY, NOW)}
    c = next(s for s in steps if s.promo.key == "C")
    assert days[date(2026, 12, 19)].price == b.price and days[date(2026, 12, 20)].price == c.price
    # Ozon не даёт поднять (цена входа ниже) — из бустинга выводят в кабинете
    low = promo("C", C.title, (2026, 12, 7), (2027, 1, 12), 1160, 7, cur=1150)
    _, todo, _ = build([lad.Choice("A", order=1, days=7), lad.Choice("B", order=2), lad.Choice("C", order=3)],
                       promos=[A, B, low], price=D(1300))
    assert next(t for t in todo if t.key == "C").kind == lad.CABINET
    # заморожена — ждать
    frozen = promo("C", C.title, (2026, 12, 7), (2027, 1, 12), 1265, 7, cur=1150, freeze=at(2026, 12, 15))
    _, todo, _ = build([lad.Choice("A", order=1, days=7), lad.Choice("B", order=2), lad.Choice("C", order=3)],
                       promos=[A, B, frozen], price=D(1300))
    assert next(t for t in todo if t.key == "C").kind == lad.WAIT


def test_buyer_price_not_above_base_price():
    """Во всех акциях 1 230 ₽, цена без скидок 1 215 ₽ — покупатель видит 1 215 ₽ (ответ владельца 17.12)."""
    steps, todo, th = build([lad.Choice(k) for k in "ABCGF"])
    days = lad.timeline(steps, todo, [], PRICE, th, TODAY, NOW)
    assert days[0].price == PRICE and days[0].lowest is None
    assert all(d.price <= PRICE for d in days)

"""Общая предельная цена в бустингах (шаг 9.2b, этапы 0 и 1): в какие акции товар войдёт и из каких выйдет при новой
цене, лесенка не отправляет ступени в бустинги, команда `admin.sh limit-price-check` только читает."""
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import update

from app.engine import limit_price as lp
from app.engine.promo_ladder import Econ, Settings, thresholds
from app.models.promo_ladder import PromoLadderAction
from tests.conftest import USER
from tests.test_deploy import run_admin
from tests.test_pricing import auth
from tests.test_promo_ladder import (  # noqa: F401
    A,
    G,
    L,
    apply,
    get_plan,
    iso,
    ozon,
    preview,
    ready,
    save,
    todo_of,
)

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
E, N = 81011, 81012


def offer(title: str, threshold, participating=False, **kw) -> lp.Offer:
    return lp.Offer(title, title, D(threshold) if threshold is not None else None, participating, **kw)


# товар владельца 6001, пороги 17.12.2026
ELASTIC, SUPER, MAX, BOOST = "Эластичный бустинг", "Новогодний супербустинг", "Новогодний максимальный бустинг", "усиление"
OWNER = {ELASTIC: 1245, SUPER: 1252, MAX: 1265, BOOST: 1265}


def inside(price) -> set[str]:
    """Где окажется товар при этой цене, если сейчас он не участвует нигде."""
    return {o.title for o in lp.effect([offer(t, x) for t, x in OWNER.items()], D(2000), D(price), NOW).joins}


def test_owner_product_levels():
    assert inside(1245) == set(OWNER)  # цена, равная порогу, — участвует
    assert inside(1250) == {SUPER, MAX, BOOST}
    assert inside(1260) == {MAX, BOOST}
    assert inside("1265.01") == set()


def test_leaves_mirror_joins():
    """Поднять цену и вернуть — те же акции: вышел из тех, в которые потом войдёт."""
    now_in = [offer(t, x, True) for t, x in OWNER.items()]
    left = lp.effect(now_in, D(1215), D(1260), NOW)
    assert {o.title for o in left.leaves} == {ELASTIC, SUPER} and not left.joins
    back = lp.effect([offer(o.title, o.threshold) for o in left.leaves], D(1260), D(1215), NOW)
    assert {o.title for o in back.joins} == {ELASTIC, SUPER} and not back.leaves


def test_edge_cases():
    past = NOW - timedelta(days=1)
    assert lp.effect([offer("x", 100, end=past)], D(200), D(90), NOW) == lp.Effect([], [], [], [])  # закончилась
    assert lp.effect([offer("x", 100)], D(90), D(90), NOW) == lp.Effect([], [], [], [])  # цена та же
    assert lp.effect([offer("x", None)], D(200), D(90), NOW) == lp.Effect([], [], [], [])  # кандидат без порога
    assert lp.effect([offer("x", None, True)], D(90), D(200), NOW).unknown  # участник без порога — не молчим
    frozen = lp.effect([offer("x", 100, True, freeze=past)], D(90), D(95), NOW)
    assert frozen.frozen and not frozen.leaves
    assert not lp.effect([offer("x", 100, True, freeze=past)], D(90), D(85), NOW).frozen  # снижать можно
    assert lp.restriction_text(D(900), D(950)) and lp.restriction_text(D(900), D(900)) is None


def test_kinds():
    assert lp.is_common_price("Эластичный бустинг. Без ограничения срока действия", None)
    assert lp.is_common_price("Новогодний максимальный бустинг: усиление", "DISCOUNT")
    assert lp.is_common_price("Скидка на сток", None) and lp.is_common_price("Акция", "STOCK_DISCOUNT")
    assert not lp.is_common_price("Распродажа стока. Январь", "DISCOUNT") and not lp.is_common_price(None, None)


# --- этап 2: уровни цены и план по дням (эталон — 6001, ответ Ozon 24.12.2026) ---

DAY = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
JAN12, FAR = datetime(2027, 1, 12, 20, 59, 59, tzinfo=UTC), datetime(2027, 12, 31, 20, 59, 59, tzinfo=UTC)
# прибыль = 0,3992 × цена − 332,476: точки расчёта сервиса 17.12 (1 230 ₽ → 158,54; 1 205 ₽ → 148,56)
ECON = Econ(D("0.3992"), D("332.476"), target_margin=D(10), low_margin=D(5))
TH = thresholds(ECON, Settings())


def owner_offers(**kw) -> list[lp.Offer]:
    return [
        offer(ELASTIC, 1245, True, end=FAR, boost_min=D(15), boost_max=D(55), price_max_boost=D(995)),
        offer(SUPER, 1252, True, end=JAN12, boost=D(65), **kw),
        offer(MAX, 1265, True, end=JAN12, boost=D(55)),
        offer(BOOST, 1265, True, end=JAN12, boost=D(55)),
    ]


def make_plan(offers, current=1245, **kw) -> lp.PricePlan:
    return lp.plan(offers, D(current), DAY, ECON, TH, **kw)


def short(plan: lp.PricePlan) -> list[tuple]:
    return [(int(s.price), s.enter.isoformat()[5:], s.exit and s.exit.isoformat()[5:]) for s in plan.steps]


def test_levels_of_owner_product():
    """Рекомендуем самую высокую цену с наибольшим бустингом — 1 252 ₽ («Супербустинг»), а не самый высокий порог."""
    out = lp.levels(owner_offers(), DAY.date(), ECON, TH)
    assert [(int(x.price), len(x.inside), x.boost) for x in out] == [(1265, 2, D(55)), (1252, 3, D(65)), (1245, 4, D(65))]
    assert [int(x.price) for x in out if x.recommended] == [1252]
    assert [x.profit for x in out] == sorted((x.profit for x in out), reverse=True)  # ниже цена — меньше прибыль
    assert lp.level_at(D(1230), owner_offers(), DAY.date(), ECON, TH).profit == D("158.54")
    # два порога с одним бустингом — дороже; бустинг неизвестен нигде — самый высокий порог
    same = lp.levels([offer("a", 100, boost=D(55)), offer("b", 90, boost=D(55))], DAY.date(), Econ(D(1), D(10), D(5), D(1)),
                     thresholds(Econ(D(1), D(10), D(5), D(1)), Settings()))
    assert [x.recommended for x in same] == [True, False]
    blind = lp.levels([offer(t, x) for t, x in OWNER.items()], DAY.date(), ECON, TH)
    assert [int(x.price) for x in blind if x.recommended] == [1265] and blind[0].boost is None


def test_elastic_boost_range():
    """Точный процент между крайними ценами знает только Ozon: показываем «от … до …», не выдумываем."""
    e = owner_offers()[0]
    assert e.boost_at(D(1246)) == (None, None) and e.boost_at(D(1245)) == (15, 15)
    assert e.boost_at(D(1100)) == (15, 55) and e.boost_at(D(995)) == (55, 55) == e.boost_at(D(900))


def test_plan_goes_down_by_thresholds_then_up():
    p = make_plan(owner_offers())
    assert short(p) == [(1265, "12-24", "12-26"), (1252, "12-27", "12-29"), (1245, "12-30", "01-01")]
    assert [s.kind for s in p.steps] == [lp.RAISE, lp.LOWER, lp.LOWER]
    assert p.steps[0].leaves == sorted([ELASTIC, SUPER]) and p.steps[1].joins == [SUPER] and p.steps[2].joins == [ELASTIC]
    assert p.end == lp.END_LEVELS and (int(p.next.price), p.next.enter, p.next.kind) == (1265, date(2027, 1, 2), lp.RAISE)
    # окна идут друг за другом без наложений и пропусков
    for a, b in zip(p.steps, p.steps[1:], strict=False):
        assert b.enter == a.exit + timedelta(days=1) and b.price < a.price


def test_plan_prices_do_not_depend_on_current_price():
    """Снижение по кругу (предупреждение Ozon): из любой цены план ведёт к тем же порогам."""
    for now_price in (600, 1100, 1245, 1265, 2000):  # от низкой цены подъём идёт частями, поэтому сравниваем цены, не даты
        assert [int(s.price) for s in make_plan(owner_offers(), now_price).steps] == [1265, 1252, 1245]
    assert make_plan(owner_offers(), 1265).steps[0].kind == lp.KEEP


def test_own_days_and_skipped_promo():
    p = make_plan(owner_offers(), days={D(1252): 7}, skip=[ELASTIC])
    assert short(p) == [(1265, "12-24", "12-26"), (1252, "12-27", "01-02")] and p.next.enter == date(2027, 1, 3)


def test_floor_stops_the_plan():
    """Порог ниже границы — не ступень; все пороги ниже — плана нет, рекомендации тоже."""
    p = make_plan([*owner_offers(), offer("Дешёвая", 900, end=JAN12, boost=D(90))])
    assert all(s.price >= TH.floor for s in p.steps) and p.end == lp.END_FLOOR
    low = [offer("Дешёвая", 900, end=JAN12, boost=D(90))]
    assert not make_plan(low).steps and make_plan(low).next is None
    [level] = lp.levels(low, DAY.date(), ECON, TH)
    assert level.status == lp.BELOW_FLOOR and not level.recommended
    # скидка сверху предельной цены: граница и маржа — по цене уже с ней
    assert lp.level_at(D(1000), [], DAY.date(), ECON, TH).status == lp.BELOW_TARGET
    cut = lp.level_at(D(1000), [], DAY.date(), ECON, TH, extra_pct=D(10))
    assert cut.status == lp.BELOW_FLOOR and cut.profit == ECON.profit(D(900))


def test_no_cost_is_not_zero():
    [level] = lp.levels([offer("x", 100)], DAY.date(), None, None)
    assert level.status == lp.UNKNOWN and level.margin is level.profit is None and not level.recommended
    assert lp.plan([offer("x", 100)], D(90), DAY, None, None).steps == []


def test_promos_end_and_start():
    """Ступень не дольше своей акции; новая акция внутри ступени — отдельной строкой; акций нет — цена не ниже цели."""
    end, start = DAY + timedelta(days=1), DAY + timedelta(days=2)
    p = make_plan([offer("Короткая", 1300, end=end), offer("Длинная", 1200, end=DAY + timedelta(days=9)),
                   offer("Будущая", 1250, start=start, end=DAY + timedelta(days=6))], 1200)
    assert short(p)[0] == (1300, "12-24", "12-25") and short(p)[1][:2] == (1250, "12-26")
    alone = make_plan([offer("Одна", 1100, end=DAY + timedelta(days=9)),
                       offer("Будущая", 1100, start=start, end=DAY + timedelta(days=5))], 1100)
    assert short(alone) == [(1100, "12-24", "01-02")] and alone.end == lp.END_PROMOS and alone.next is None
    assert alone.steps[0].changes == [(date(2026, 12, 26), "Будущая", True), (date(2026, 12, 30), "Будущая", False)]
    assert alone.idle_price == TH.anchor > 1100
    # после перерыва новая акция с порогом ниже прежней цены — новый цикл, а не молчание
    later = make_plan([offer("Одна", 1250, end=DAY + timedelta(days=4)),
                       offer("Новая", 1150, start=DAY + timedelta(days=8), end=DAY + timedelta(days=20))], 1250)
    assert later.end == lp.END_PROMOS and later.steps[0].exit == date(2026, 12, 28)
    assert (later.next.price, later.next.enter, later.next.kind) == (D(1150), date(2027, 1, 1), lp.LOWER)
    # одна постоянная акция — держим цену, а не поднимаем и опускаем по кругу
    forever = make_plan([owner_offers()[0]])
    assert short(forever) == [(1245, "12-24", None)] and forever.next is None and forever.end == lp.END_LEVELS


def test_raise_waits_for_freeze_and_goes_by_20_pct():
    frozen = make_plan(owner_offers(freeze=DAY - timedelta(hours=1)))
    assert frozen.raise_blocked == [SUPER]
    assert [int(s.price) for s in frozen.steps] == [1245]  # снижать можно, поднимать нельзя
    assert frozen.next is None and frozen.steps[0].exit is None  # потом остаётся один «Эластичный» — выше некуда
    p = make_plan(owner_offers(), 800)
    assert p.steps[0].path == [D(960), D(1152), D(1265)]
    assert all(b <= a * D("1.2") for a, b in zip([D(800), *p.steps[0].path], p.steps[0].path, strict=False))
    assert p.steps[0].exit == date(2026, 12, 28)  # два дня подъёма + три дня ступени


def boosts(ozon) -> None:  # noqa: F811
    """Товар 2001 (900 ₽) в «Эластичном» по порогу 950; «Максимальный» начнётся через 3 дня, порог 880."""
    ozon.actions |= {
        E: {"id": E, "title": "Эластичный бустинг", "date_start": iso(-30), "date_end": iso(300), "freeze_date": ""},
        N: {"id": N, "title": "Максимальный бустинг", "date_start": iso(3), "date_end": iso(20), "freeze_date": ""},
    }
    ozon.max_price |= {E: {2001: "950"}, N: {2001: "880"}}
    ozon.members[E] = {2001: "900"}
    ozon.actions[G]["title"], ozon.members[G] = "Весенняя скидка", {}


async def test_price_change_shows_promos(sessions, client, tokens, ozon):  # noqa: F811
    boosts(ozon)
    env = await ready(sessions, client, tokens, ozon)
    pid = env["p"][2001]

    async def warn(price):
        r = await client.post("/api/v1/prices/preview", json={"product_id": pid, "price": price}, headers=auth(tokens))
        assert r.status_code == 200, r.text
        return " ".join(r.json()["warnings"])

    low = await warn("870")
    assert "войдёт в акции: «Максимальный бустинг» (порог 880 ₽, с " in low and "весь остаток" in low
    assert "выйдет" not in low
    high = await warn("960")
    assert "выйдет из акций: «Эластичный бустинг» (порог 950 ₽)" in high and "войдёт" not in high
    same = await warn("910")
    assert "войдёт" not in same and "выйдет" not in same
    # цены списком: то же предупреждение, поэтому без галочки «с предупреждением» такая цена не уйдёт
    r = await client.post("/api/v1/prices/bulk/preview", json={"items": [
        {"product_id": pid, "price": "870"}, {"product_id": env["p"][2002], "price": "870"}]}, headers=auth(tokens))
    rows = {i["product"]["id"]: i for i in r.json()["items"]}
    assert "войдёт в акции" in " ".join(rows[pid]["warnings"]) and rows[pid]["group"] == "warn"
    assert "войдёт" not in " ".join(rows[env["p"][2002]]["warnings"])  # чужие акции другому товару не приписываем
    assert ozon.imports == [] and ozon.writes == []


async def test_promo_entry_says_price_is_common(sessions, client, tokens, ozon):  # noqa: F811
    boosts(ozon)
    ozon.max_price[E][2001] = "860"
    ozon.members[E] = {}
    env = await ready(sessions, client, tokens, ozon)
    path = f"/api/v1/promotions/{env['promo'][N]}/products/{env['p'][2001]}/join"
    p = (await client.post(path, json={"action_price": "850"}, headers=auth(tokens))).json()
    text = " ".join(p["warnings"])
    assert "850 ₽ станет предельной ценой товара вместо 900 ₽" in text
    assert "войдёт в акции: «Эластичный бустинг» (порог 860 ₽)" in text and "«Максимальный бустинг»" not in text
    # обычная акция — своя цена, предупреждения нет
    path = f"/api/v1/promotions/{env['promo'][A]}/products/{env['p'][2001]}/join"
    p = (await client.post(path, json={"action_price": "790"}, headers=auth(tokens))).json()
    assert "предельной ценой" not in " ".join(p["warnings"])


async def test_ladder_does_not_send_to_boosts(sessions, client, tokens, ozon):  # noqa: F811
    """Бустинги — в «Общей цене»: лесенка их не показывает, не принимает и не отправляет сделанное раньше."""
    boosts(ozon)
    env = await ready(sessions, client, tokens, ozon)
    r = await client.post(f"{L}/products/{env['p'][2001]}/save",
                          json={"steps": [{"promotion_id": env["promo"][N]}]}, headers=auth(tokens))
    assert r.status_code == 400
    plan = await save(client, tokens, env, [A])
    assert plan["common_count"] == 2 and not {env["promo"][E], env["promo"][N]} & {p["promotion_id"] for p in plan["promos"]}
    assert todo_of(plan, env)[("join", A)]["sendable"]
    pv = await preview(client, tokens, env, [(2001, "join", A)])
    # предпросмотр ступени в бустинге, сделанный до обновления сервиса, не уходит
    async with sessions() as db:
        await db.execute(update(PromoLadderAction).values(promotion_id=uuid.UUID(env["promo"][N]), price=D(870)))
        await db.commit()
    r = (await apply(client, tokens, pv["batch_id"])).json()
    assert [i["status"] for i in r["items"]] == ["rejected"] and ozon.writes == []


async def test_admin_limit_price_check(sessions, client, tokens, ozon):  # noqa: F811
    boosts(ozon)
    ozon.members[E] = {2001: "940"}
    await ready(sessions, client, tokens, ozon)
    code, text = await run_admin(sessions, "limit-price-check", USER["email"], "--offer", "lad-6001", "--offer", "НЕТ")
    assert code == 0, text
    assert "LAD-6001: цена товара в Ozon 900" in text and "LAD-6002" not in text
    assert "«Эластичный бустинг» — action_type STOCK_SALE, участвует, считаем с общей ценой" in text
    assert "«Распродажа недели» — action_type STOCK_SALE, может участвовать, считаем со своей ценой" in text
    assert '"max_action_price": {"amount": "950"' in text
    assert "цена в них одна, но цена товара другая (900" in text
    assert "Нет в каталоге: нет" in text
    assert ozon.writes == [] and ozon.imports == [] and "secretOZON" not in text


# ── этап 3: одна цена и продолжение цикла ──
def _days(p):
    return [(int(s.price), s.enter, s.exit) for s in p.steps]


def test_single_price_changes_only_with_promos():
    """«Одна цена»: рекомендуемая, пока идут акции; «Супербустинг» закончился — остаётся «Эластичный»."""
    p = lp.hold(owner_offers(), D(1245), DAY, ECON, TH)
    assert _days(p) == [(1252, date(2026, 12, 24), date(2027, 1, 12)), (1245, date(2027, 1, 13), None)]
    own = lp.hold(owner_offers(), D(1245), DAY, ECON, TH, price=D(1260))
    assert _days(own) == [(1260, date(2026, 12, 24), date(2027, 1, 12))]  # дальше ни в одной акции её нет


def test_cycle_goes_on_from_current_step():
    offers = owner_offers()
    # 1 252 стоит второй день — ещё два вместе с сегодняшним, потом 1 245
    p = lp.plan(offers, D(1252), DAY, ECON, TH, since=date(2026, 12, 23))
    assert _days(p)[:2] == [(1252, date(2026, 12, 24), date(2026, 12, 25)), (1245, date(2026, 12, 26), date(2026, 12, 28))]
    # срок вышел — сегодня следующая ступень; последняя отстояла — новый цикл сверху
    assert lp.plan(offers, D(1252), DAY, ECON, TH, since=date(2026, 12, 20)).steps[0].price == D(1245)
    assert lp.plan(offers, D(1245), DAY, ECON, TH, since=date(2026, 12, 20)).steps[0].price == D(1265)


def test_next_price_not_more_than_20_pct():
    assert lp.next_price(D(1000), D(1100)) == D(1100)
    assert (lp.next_price(D(1000), D(2000)), lp.next_price(D(1000), D(500))) == (D(1200), D(800))
    assert lp.next_price(None, D(500)) == D(500)


def test_price_kinds():
    assert lp.price_kind("Новогодний супербустинг", "STOCK_DISCOUNT") == lp.COMMON
    assert lp.price_kind("Распродажа стока. Январь", "STOCK_SALE") == lp.OWN
    assert lp.price_kind("Дополнительная скидка 10%", None) == lp.price_kind("Акция", None, voucher=True) == lp.PERCENT
    assert lp.own_known("Распродажа стока", None) and not lp.own_known("Неделя подшипников", "SOMETHING")

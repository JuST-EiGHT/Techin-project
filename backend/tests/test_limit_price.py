"""Общая предельная цена в бустингах (шаг 9.2b, этапы 0 и 1): в какие акции товар войдёт и из каких выйдет при новой
цене, лесенка не отправляет ступени в бустинги, команда `admin.sh limit-price-check` только читает."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import update

from app.engine import limit_price as lp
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
    boosts(ozon)
    env = await ready(sessions, client, tokens, ozon)
    plan = await save(client, tokens, env, [A, N])
    todo = todo_of(plan, env)
    assert todo[("join", N)]["locked"] and not todo[("join", N)]["sendable"] and not todo[("join", N)]["ready"]
    assert todo[("join", A)]["sendable"] and not todo[("join", A)]["locked"]  # своя цена — как раньше
    pv = await preview(client, tokens, env, [(2001, "join", N), (2001, "join", A)])
    status = {i["promotion_id"]: i for i in pv["items"]}
    assert status[env["promo"][N]]["status"] == "blocked"
    assert "одна предельная цена на все акции" in status[env["promo"][N]]["errors"][0]
    # предпросмотр, сделанный до обновления сервиса, тоже не уходит
    async with sessions() as db:
        await db.execute(update(PromoLadderAction).where(
            PromoLadderAction.promotion_id == uuid.UUID(env["promo"][N])).values(status="preview", price=D(870)))
        await db.commit()
    r = (await apply(client, tokens, pv["batch_id"])).json()
    done = {i["promotion_id"]: i["status"] for i in r["items"]}
    assert done[env["promo"][N]] == "rejected"
    assert all(body["action_id"] != N for _, body in ozon.writes)
    assert (await client.get(f"{L}", headers=auth(tokens))).status_code == 200
    assert (await get_plan(client, tokens, env))["steps"]


async def test_admin_limit_price_check(sessions, client, tokens, ozon):  # noqa: F811
    boosts(ozon)
    ozon.members[E] = {2001: "940"}
    await ready(sessions, client, tokens, ozon)
    code, text = await run_admin(sessions, "limit-price-check", USER["email"], "--offer", "lad-6001", "--offer", "НЕТ")
    assert code == 0, text
    assert "LAD-6001: цена товара в Ozon 900" in text and "LAD-6002" not in text
    assert "«Эластичный бустинг» — action_type DISCOUNT, участвует, считаем с общей ценой" in text
    assert "«Распродажа недели» — action_type DISCOUNT, может участвовать, считаем со своей ценой" in text
    assert '"max_action_price": {"amount": "950"' in text
    assert "цена в них одна, но цена товара другая (900" in text
    assert "Нет в каталоге: нет" in text
    assert ozon.writes == [] and ozon.imports == [] and "secretOZON" not in text

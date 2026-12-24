"""План общей цены в бустингах (шаг 9.2b, этапы 3–4) — сценарии владельца на фейковом Ozon:
- рекомендация, сохранение версий, продолжение цикла по дням, «одна цена»;
- предпросмотр → отправка ровно один раз, сверка «вошёл / вышел»;
- защиты: план не сохранён или устарел, порог изменился до и после предпросмотра, план изменили, не больше 20 % за раз;
- после акции — вернуть цену; автодобавление; скидка от общей цены; история порогов; разделение по магазинам.
В фейке участие в бустингах следует за ценой товара, как у Ozon с 12.10.2026.
Расчёт — tests/test_limit_price.py."""
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from itertools import pairwise

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.api.v1 import limit_price as api_mod
from app.core.config import settings
from app.integrations.ozon import client as client_mod
from app.models.audit import AuditLog
from app.models.limit_plan import (
    LimitPlan,
    LimitPlanAction,
    LimitPlanStep,
    LimitPlanVersion,
)
from app.models.price_change import PriceChange
from app.models.product import ProductPrice
from app.models.promotion import PromotionThresholdSnapshot
from app.services import limit_plan as svc
from tests.test_pricing import auth
from tests.test_promo_ladder import (  # noqa: F401 — foreign_keys: фикстура
    LadderOzon,
    foreign_keys,
    iso,
    ready,
    sync,
)

L = "/api/v1/limit-price"
E, S, M, SALE, X = 91001, 91002, 91003, 91004, 91005
COMMON = (E, S, M)


class BoostOzon(LadderOzon):
    """6001 владельца в масштабе цены 900 ₽: «Эластичный» 880, «Супербустинг» 890, «Максимальный» 900."""

    def __init__(self, mock: respx.MockRouter) -> None:
        super().__init__(mock)
        month = {"date_start": iso(-3), "date_end": iso(40), "freeze_date": ""}
        self.actions = {
            E: {"id": E, "title": "Эластичный бустинг", "action_type": "ELASTIC_BOOSTING", **month, "date_end": iso(300)},
            S: {"id": S, "title": "Новогодний супербустинг", "action_type": "STOCK_DISCOUNT", **month,
                "description": "Продвижение: бустинг до 65% в поиске"},
            M: {"id": M, "title": "Новогодний максимальный бустинг", "action_type": "STOCK_DISCOUNT", **month,
                "description": "Продвижение: бустинг до 55% в поиске"},
            SALE: {"id": SALE, "title": "Распродажа стока. Январь", **month},
        }
        self.max_price = {E: {2001: "880"}, S: {2001: "890"}, M: {2001: "900"}, SALE: {2001: "500"}}
        self.extra = {(E, 2001): {"min_boost": 15, "max_boost": 55, "price_max_elastic": {"amount": "700"}}}
        self.members = {}
        self.auto: dict[int, str] = {}  # товар → цена до автодобавления

    def _list(self, request: httpx.Request, active: bool) -> httpx.Response:
        action = json.loads(request.content)["action_id"]
        if action in COMMON:  # цена товара не выше порога — участвует, выше — нет
            self.members[action] = {pid: self.prices[pid]["price"] for pid, m in self.max_price.get(action, {}).items()
                                    if D(self.prices[pid]["price"]) <= D(m)}
            for pid, before in self.auto.items():
                self.extra[(action, pid)] = {**self.extra.get((action, pid), {}), "add_mode": "AUTO",
                                             "action_price_before_auto_add": {"amount": before}}
        return super()._list(request, active)


@pytest.fixture
def ozon(monkeypatch):
    monkeypatch.setattr(client_mod, "NETWORK_BACKOFF", (0, 0, 0))
    monkeypatch.setattr(client_mod, "SERVER_RETRY_DELAY", 0)
    with respx.mock(base_url=settings.OZON_API_URL, assert_all_called=False) as mock:
        yield BoostOzon(mock)


@pytest.fixture(autouse=True)
def rechecks(monkeypatch):
    out: list[uuid.UUID] = []
    monkeypatch.setattr(api_mod, "_recheck", out.append)
    return out


async def get(client, tokens, env, pid=2001) -> dict:
    r = await client.get(f"{L}/products/{env['p'][pid]}", headers=auth(tokens))
    assert r.status_code == 200, r.text
    return r.json()


async def post(client, tokens, env, what, body=None, pid=2001):
    return await client.post(f"{L}/products/{env['p'][pid]}/{what}", json=body, headers=auth(tokens))


async def save(client, tokens, env, **body) -> dict:
    r = await post(client, tokens, env, "save", body)
    assert r.status_code == 200, r.text
    return r.json()


async def set_price(sessions, ozon, env, price, *, at=None, pid=2001) -> None:
    """Цена изменилась в кабинете Ozon и загружена в сервис."""
    ozon.prices[pid]["price"] = str(price)
    async with sessions() as db:
        db.add(ProductPrice(product_id=uuid.UUID(env["p"][pid]), snapshot_at=at or datetime.now(UTC), price=D(price),
                            old_price=D(1200), min_price=D(0), commission_pct=D(38), acquiring=D("13.5")))
        await db.commit()


def prices(plan) -> list[D]:
    return [D(s["price"]) for s in plan["steps"]]


async def test_recommendation_and_versions(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    plan = await get(client, tokens, env)
    assert not plan["has_plan"] and plan["mode"] == "steps" and plan["problem"] is None
    # уровни сверху вниз; рекомендован самый высокий с наибольшим бустингом — «Супербустинг» 65 %
    assert [(D(x["price"]), D(x["boost"]), x["recommended"]) for x in plan["levels"]] == [
        (D(900), D(55), False), (D(890), D(65), True), (D(880), D(65), False)]
    assert prices(plan) == [D(900), D(890), D(880)] and plan["own_count"] == 1
    assert plan["todo"]["kind"] == "hold"  # 900 ₽ уже стоит — первая ступень

    saved = await save(client, tokens, env, mode="steps", hold_days=2, days={"890": 5})
    assert saved["version_no"] == 1 and saved["hold_days"] == 2 and saved["steps"][1]["days"] == 5
    enter = [date.fromisoformat(s["enter"]) for s in saved["steps"]]
    assert [(b - a).days for a, b in pairwise(enter)] == [2, 5]
    again = await save(client, tokens, env, mode="single")
    assert again["version_no"] == 2 and again["mode"] == "single" and prices(again)[0] == D(890)
    h = (await client.get(f"{L}/products/{env['p'][2001]}/history", headers=auth(tokens))).json()
    assert [v["no"] for v in h["versions"]] == [2, 1] and [D(s["price"]) for s in h["versions"][1]["steps"]] == [900, 890, 880]
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(LimitPlan)) == 1
        assert await db.scalar(select(func.count()).select_from(LimitPlanStep)) >= 4

    over = (await client.get(L, headers=auth(tokens))).json()
    assert [r["product"]["offer_id"] for r in over["items"]] == ["LAD-6001"]
    assert over["counts"] == {"all": 1, "due": 1, "active": 1, "can_start": 0, "stale": 0}
    own = (await client.get("/api/v1/promo-ladder", headers=auth(tokens))).json()
    assert (own["common_count"], over["own_count"]) == (1, own["own_count"])


async def test_what_if_and_bad_choice(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    r = await client.get(f"{L}/products/{env['p'][2001]}/level", params={"price": "885"}, headers=auth(tokens))
    assert r.json()["inside"] and "Эластичный бустинг" not in r.json()["inside"]
    calc = (await post(client, tokens, env, "calculate", {"mode": "single", "price": "885"})).json()
    assert prices(calc)[0] == D(885) and calc["todo"]["kind"] == "lower" and not calc["has_plan"]
    r = await post(client, tokens, env, "calculate", {"mode": "steps", "skip": [str(uuid.uuid4())]})
    assert r.status_code == 400
    # ради «Супербустинга» цену не снижаем — ступени 890 нет
    s = next(o["promotion_id"] for o in (await get(client, tokens, env))["offers"] if "супер" in o["title"])
    assert prices((await post(client, tokens, env, "calculate", {"skip": [s]})).json()) == [D(900), D(880)]


async def test_send_exactly_once_and_check(sessions, client, tokens, ozon, rechecks, monkeypatch):
    env = await ready(sessions, client, tokens, ozon)
    r = await post(client, tokens, env, "preview")
    assert r.status_code == 400 and "сохраните план" in r.json()["detail"]
    await save(client, tokens, env, mode="single")  # рекомендуемая — 890
    pv = (await post(client, tokens, env, "preview")).json()
    assert D(pv["price"]["price_after"]) == D(890) and pv["price"]["can_apply"], pv
    assert any("войдёт в акции: «Новогодний супербустинг»" in w for w in pv["price"]["warnings"])
    assert ozon.imports == [] and ozon.writes == []
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 200, r.text
    assert [i["prices"][0]["price"] for i in ozon.imports] == ["890.00"] and ozon.writes == []  # только через цену товара
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 409 and len(ozon.imports) == 1
    assert rechecks == [env["user_id"]]
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(PriceChange).where(PriceChange.is_applied)) == 1
        assert await db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "price.update")) == 1
    plan = await get(client, tokens, env)
    assert plan["todo"]["kind"] == "hold" and plan["check"]["status"] == "pending"  # акции ещё не загружены
    monkeypatch.setattr(svc, "CHECK_AFTER", timedelta(0))
    await sync(sessions, env["user_id"])
    assert (await get(client, tokens, env))["check"] == {"status": "ok", "texts": []}
    r = await post(client, tokens, env, "preview")
    assert r.status_code == 409 and "уже по плану" in r.json()["detail"]


async def test_check_tells_when_ozon_did_not_let_in(sessions, client, tokens, ozon, monkeypatch):
    monkeypatch.setattr(svc, "CHECK_AFTER", timedelta(0))
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, mode="single")
    pv = (await post(client, tokens, env, "preview")).json()
    await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    ozon.max_price[S][2001] = "885"  # Ozon сдвинул порог вслед за ценой
    await sync(sessions, env["user_id"])
    plan = await get(client, tokens, env)
    assert plan["check"]["status"] == "differs" and "ждали, что товар войдёт" in plan["check"]["texts"][0]
    assert any("порог был 890 ₽, стал 885 ₽" in s for s in plan["stale"])


async def test_threshold_changed_in_ozon(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, mode="single")
    pv = (await post(client, tokens, env, "preview")).json()
    ozon.max_price[S][2001] = "870"  # после предпросмотра
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 409 and "порог был 890 ₽, стал 870 ₽" in r.json()["detail"] and ozon.imports == []
    r = await post(client, tokens, env, "preview")  # и до предпросмотра: в сервисе ещё старый порог
    assert r.status_code == 409 and "Обновить" in r.json()["detail"]
    await sync(sessions, env["user_id"])
    r = await post(client, tokens, env, "preview")
    assert r.status_code == 409 and "План устарел" in r.json()["detail"]
    plan = await save(client, tokens, env, mode="single")  # пересохранили — снова можно
    assert plan["stale"] == [] and D(plan["todo"]["goal"]) == D(870)


async def test_plan_changed_after_preview(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, mode="single")
    pv = (await post(client, tokens, env, "preview")).json()
    await save(client, tokens, env, mode="single", price="880")
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 409 and "План изменили" in r.json()["detail"] and ozon.imports == []


async def test_new_promo_makes_plan_stale_but_ended_one_does_not(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, mode="steps")
    ozon.actions[X] = {"id": X, "title": "Бустинг выходного дня", "action_type": "STOCK_DISCOUNT",
                       "date_start": iso(-1), "date_end": iso(5), "freeze_date": ""}
    ozon.max_price[X] = {2001: "895"}
    await sync(sessions, env["user_id"])
    assert (await get(client, tokens, env))["stale"] == ["Новая акция «Бустинг выходного дня»: порог 895 ₽."]
    async with sessions() as db:  # через 45 дней: «Супербустинг» и «Максимальный» закончились в срок
        later = await svc.product_view(db, env["user_id"], uuid.UUID(env["p"][2001]),
                                       now=datetime.now(UTC) + timedelta(days=45))
    assert later.stale == [] and [int(s.price) for s in later.plan.steps] == [880]


async def test_cycle_continues_from_price_in_ozon(sessions, client, tokens, ozon):
    """Дни ступени идут от того, с какого дня стоит цена: опоздали — следующая сдвигается; цикл прошёл — новый."""
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, mode="steps", hold_days=3)  # 900 уже стоит: её дни — с сегодня
    now, pid = datetime.now(UTC), uuid.UUID(env["p"][2001])

    async def todo(days: float):
        async with sessions() as db:
            v = await svc.product_view(db, env["user_id"], pid, now=now + timedelta(days=days))
        return v.todo.kind, int(v.todo.goal)

    assert await todo(2) == ("hold", 900)
    assert await todo(3) == ("lower", 890) == await todo(5)
    await set_price(sessions, ozon, env, 890, at=now + timedelta(days=5))  # отправили на два дня позже
    assert await todo(7) == ("hold", 890) and await todo(8) == ("lower", 880)
    await set_price(sessions, ozon, env, 880, at=now + timedelta(days=8))
    assert await todo(10) == ("hold", 880) and await todo(11) == ("raise", 900)  # последняя ступень прошла
    async with sessions() as db:  # правка плана цикл не сбрасывает
        v = (await db.execute(select(LimitPlanVersion))).scalar_one()
        assert v.cycle_kept


async def test_big_change_goes_in_parts(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await set_price(sessions, ozon, env, 600)
    await sync(sessions, env["user_id"])
    plan = await save(client, tokens, env, mode="steps")
    # с 600 до 900 — больше 20 %: сначала 720, и 720 — не ступень плана, а половина подъёма
    assert (plan["todo"]["kind"], D(plan["todo"]["goal"]), D(plan["todo"]["price"])) == ("raise", D(900), D(720))
    assert plan["steps"][0]["parts"] == 3
    pv = (await post(client, tokens, env, "preview")).json()
    assert D(pv["goal"]) == D(900) and pv["price"]["can_apply"], pv["price"]["errors"]
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 200, r.text
    plan = await get(client, tokens, env)
    assert (D(plan["todo"]["goal"]), D(plan["todo"]["price"])) == (D(900), D(864))
    pv = (await post(client, tokens, env, "preview")).json()  # пауза §8: одно изменение товара в час
    assert not pv["price"]["can_apply"]
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 400 and len(ozon.imports) == 1


async def test_restore_price_when_promos_ended(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await set_price(sessions, ozon, env, 500)
    await sync(sessions, env["user_id"])
    plan = await get(client, tokens, env)
    pid = uuid.UUID(env["p"][2001])
    async with sessions() as db:
        v = await svc.product_view(db, env["user_id"], pid, now=datetime.now(UTC) + timedelta(days=400))
    assert v.offers == [] or v.todo.kind == "restore"
    assert v.todo.kind == "restore" and v.todo.price == D(600) < v.todo.goal and D(plan["target"]) < v.todo.goal


async def test_all_thresholds_below_floor(sessions, client, tokens, ozon):
    ozon.max_price.update({E: {2001: "390"}, S: {2001: "395"}, M: {2001: "398"}})
    env = await ready(sessions, client, tokens, ozon)
    plan = await get(client, tokens, env)
    assert D(plan["floor"]) > D(398) and {x["status"] for x in plan["levels"]} == {"below_floor"}
    assert plan["steps"] == [] and not any(x["recommended"] for x in plan["levels"]) and plan["todo"] is None


async def test_percent_discount_has_no_own_price(sessions, client, tokens, ozon):
    ozon.actions[X] = {"id": X, "title": "Дополнительная скидка 10%", "action_type": "DISCOUNT", "date_start": iso(-1),
                       "date_end": iso(5), "freeze_date": "", "discount_type": "PERCENT", "discount_value": 10}
    ozon.max_price[X] = {2001: "850"}
    env = await ready(sessions, client, tokens, ozon)
    plan = await get(client, tokens, env)
    [x] = plan["extras"]
    assert (D(x["pct"]), D(x["price"]), x["participating"]) == (D(10), D(810), False)
    assert D(x["margin"]) < D(plan["now"]["margin"])
    own = (await client.get(f"/api/v1/promo-ladder/products/{env['p'][2001]}", headers=auth(tokens))).json()
    assert [p["title"] for p in own["promos"]] == ["Распродажа стока. Январь"] and own["common_count"] == 4


async def test_unknown_type_is_shown_but_not_recommended(sessions, client, tokens, ozon):
    ozon.actions[X] = {"id": X, "title": "Неделя подшипников", "action_type": "SOMETHING_NEW", "date_start": iso(1),
                       "date_end": iso(9), "freeze_date": ""}
    ozon.max_price[X] = {2001: "850"}
    env = await ready(sessions, client, tokens, ozon)
    own = (await client.get(f"/api/v1/promo-ladder/products/{env['p'][2001]}", headers=auth(tokens))).json()
    got = {p["title"]: (p["unknown_type"], p["in_plan"]) for p in own["promos"]}
    assert got == {"Неделя подшипников": (True, False), "Распродажа стока. Январь": (False, True)}


async def test_auto_add_and_threshold_history(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    ozon.auto[2001] = "900"
    await set_price(sessions, ozon, env, 880)
    ozon.max_price[E][2001] = "875"
    await sync(sessions, env["user_id"])
    await sync(sessions, env["user_id"])  # ничего не изменилось — новых снимков нет
    plan = await get(client, tokens, env)
    auto = {o["title"]: (o["auto_added"], o["price_before_auto_add"]) for o in plan["offers"]}
    assert auto["Новогодний супербустинг"] == (True, "900.00") and auto["Эластичный бустинг"] == (False, None)
    async with sessions() as db:
        rows = (await db.execute(select(PromotionThresholdSnapshot).where(
            PromotionThresholdSnapshot.promotion_id == uuid.UUID(env["promo"][E]))
            .order_by(PromotionThresholdSnapshot.snapshot_at))).scalars().all()
    assert [(r.threshold, r.price, r.price_max_boost) for r in rows] == [(D(880), D(900), D(700)), (D(875), D(880), D(700))]


async def test_ladder_steps_in_boosts_stay_in_history(sessions, client, tokens, ozon):
    """Лесенка, сохранённая до 9.2b со ступенями в бустингах: в плане их больше нет, в истории — остались."""
    from app.models.promo_ladder import PromoLadder, PromoLadderStep, PromoLadderVersion
    env = await ready(sessions, client, tokens, ozon)
    now = datetime.now(UTC)
    async with sessions() as db:
        lr = PromoLadder(id=uuid.uuid4(), user_id=env["user_id"], product_id=uuid.UUID(env["p"][2001]), created_at=now)
        db.add(lr)
        await db.flush()
        v = PromoLadderVersion(id=uuid.uuid4(), ladder_id=lr.id, no=3, created_at=now, reason="edited", settings={}, basis={})
        db.add(v)
        await db.flush()
        db.add(PromoLadderStep(version_id=v.id, promotion_id=uuid.UUID(env["promo"][S]), group_no=1, position=1,
                               role="anchor", price=D(890), status="ok"))
        await db.commit()
    url = f"/api/v1/promo-ladder/products/{env['p'][2001]}"
    plan = (await client.get(url, headers=auth(tokens))).json()
    assert not plan["has_ladder"] and plan["stale"] == [] and plan["recommended"]
    r = await client.post(f"{url}/save", json={"steps": [{"promotion_id": env["promo"][SALE]}]}, headers=auth(tokens))
    assert r.status_code == 200 and r.json()["version_no"] == 4 and r.json()["has_ladder"]
    h = (await client.get(f"{url}/history", headers=auth(tokens))).json()
    assert [x["no"] for x in h["versions"]] == [4, 3]


async def test_join_boost_keeps_price_safety(sessions, client, tokens, ozon):
    """Вход в бустинг (4.3) меняет цену товара — лимит 20 % за раз тот же, что в «Ценах»."""
    env = await ready(sessions, client, tokens, ozon)
    url = f"/api/v1/promotions/{env['promo'][E]}/products/{env['p'][2001]}/join"
    r = await client.post(url, json={"action_price": "600"}, headers=auth(tokens))
    assert any("больше чем на 20 %" in e and "720" in e for e in r.json()["errors"]), r.text


async def test_close_and_other_store(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, mode="single")
    pv = (await post(client, tokens, env, "preview")).json()
    who = {"email": "other@example.com", "password": "strongpass1", "full_name": "Другой"}
    await client.post("/api/v1/auth/register", json=who)
    other = (await client.post("/api/v1/auth/login", json={"email": who["email"], "password": who["password"]})).json()
    for r in (await client.get(f"{L}/products/{env['p'][2001]}", headers=auth(other)),
              await client.post(f"{L}/products/{env['p'][2001]}/save", json={}, headers=auth(other)),
              await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(other))):
        assert r.status_code == 404
    assert (await client.get(L, headers=auth(other))).json()["items"] == []
    r = await post(client, tokens, env, "close")
    assert r.status_code == 200 and not r.json()["has_plan"]
    r = await client.post(f"{L}/actions/{pv['action_id']}/apply", headers=auth(tokens))
    assert r.status_code == 409 and ozon.imports == []
    async with sessions() as db:
        assert (await db.execute(select(LimitPlan.closed_at))).scalar_one() is not None
        assert (await db.execute(select(LimitPlanAction.status))).scalar_one() == "stale"
    assert (await save(client, tokens, env, mode="single"))["version_no"] == 1  # новый план


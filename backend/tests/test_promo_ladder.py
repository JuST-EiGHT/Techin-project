"""Лесенка акций (шаг 9.2) — сценарии владельца на фейковом Ozon (docs/PROMO_LADDER.md):
- план-рекомендация и сохранение версий;
- предпросмотр → отправка ровно один раз;
- устаревший план; данные Ozon разошлись с сервисом — в предпросмотре и перед отправкой;
- частичный сбой Ozon;
- подтверждение длинного списка;
- защитный подъём вместе с зачёркнутой;
- напоминания;
- разделение по магазинам.
Расчёт ступеней по эталонам — tests/test_promo_ladder_engine.py."""
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP
from decimal import Decimal as D

import httpx
import pytest
import respx
from sqlalchemy import func, select, text

from app.core.config import settings
from app.integrations.ozon import client as client_mod
from app.integrations.ozon.client import OzonClient
from app.models.anomaly import Anomaly
from app.models.api_credential import ApiCredential
from app.models.audit import AuditLog
from app.models.product import Product, ProductPrice
from app.models.promo_ladder import PromoLadder, PromoLadderAction, PromoLadderVersion
from app.models.promotion import PromotionProduct
from app.services import anomalies
from app.services import promo_ladder as svc
from app.services.encryption import encrypt
from app.services.sync import promotions as sync_mod
from app.services.sync.finance import today_msk
from tests.test_pricing import add_sales, auth, user_id_of

API_KEY = "a1b2c3d4-0000-4bad-beef-secretOZONkey"
L = "/api/v1/promo-ladder"
NOW = datetime.now(UTC)
OFFERS = {2001: "LAD-6001", 2002: "LAD-6002", 2003: "LAD-6003"}
A, B, F, G = 81001, 81002, 81003, 81004


def iso(days: float) -> str:
    return (NOW + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class LadderOzon:
    """Фейковый Ozon: акции, участники и кандидаты, цены товаров; вход, выход и цена меняют его состояние."""

    def __init__(self, mock: respx.MockRouter) -> None:
        self.prices = {pid: {"price": "900", "old_price": "1200", "min_price": "0", "marketing_seller_price": "900"}
                       for pid in OFFERS}
        self.prices[2003] = {"price": "450", "old_price": "460", "min_price": "0", "marketing_seller_price": "450"}
        self.actions = {
            A: {"id": A, "title": "Распродажа недели", "date_start": iso(2), "date_end": iso(8), "freeze_date": iso(4)},
            B: {"id": B, "title": "Скидка дня", "date_start": iso(5), "date_end": iso(6), "freeze_date": ""},
            F: {"id": F, "title": "Последний шанс", "date_start": iso(10), "date_end": iso(15), "freeze_date": ""},
            G: {"id": G, "title": "Скидка на сток", "date_start": iso(-3), "date_end": iso(30), "freeze_date": ""},
        }
        self.max_price = {A: {2001: "800", 2002: "800"}, B: {2001: "500"}, F: {2001: "400"}, G: {2001: "880"}}
        self.members: dict[int, dict[int, str]] = {G: {2001: "450"}}  # участники: акция → товар → цена в акции
        self.reject: set[tuple[int, int]] = set()  # (акция, товар), которые Ozon не примет
        self.extra: dict[tuple[int, int], dict] = {}  # (акция, товар) → свои поля строки (бустинг и т. п.)
        self.writes: list[tuple[str, dict]] = []
        self.imports: list[dict] = []
        mock.get("/v1/actions").mock(side_effect=lambda r: httpx.Response(200, json={"result": [
            {"action_type": "DISCOUNT", "description": "", **a, "is_participating": bool(self.members.get(i))}
            for i, a in self.actions.items()]}))
        mock.post("/v2/actions/products").mock(side_effect=lambda r: self._list(r, True))
        mock.post("/v2/actions/candidates").mock(side_effect=lambda r: self._list(r, False))
        mock.post("/v2/actions/auto-add/products/list").mock(return_value=httpx.Response(200, json={"products": []}))
        mock.post("/v5/product/info/prices").mock(side_effect=self._prices)
        mock.post("/v1/product/import/prices").mock(side_effect=self._import)
        mock.post("/v1/actions/products/update").mock(side_effect=self._update)
        mock.post("/v2/actions/products/deactivate").mock(side_effect=self._deactivate)

    def _list(self, request: httpx.Request, active: bool) -> httpx.Response:
        action = json.loads(request.content)["action_id"]
        members = self.members.get(action, {})
        out = []
        for pid, m in self.max_price.get(action, {}).items():
            if (pid in members) != active:
                continue
            item = {"id": pid, "price": {"amount": self.prices[pid]["price"], "currency": "RUB"},
                    "max_action_price": {"amount": m, "currency": "RUB"}, "add_mode": "MANUAL",
                    "action_price": {"amount": members.get(pid, "0"), "currency": "RUB"}}
            if not active:
                item.update(min_stock=1, recommended_stock=2)
            item.update(self.extra.get((action, pid), {}))
            out.append(item)
        return httpx.Response(200, json={"products": out, "last_id": "", "total": len(out)})

    def _prices(self, request: httpx.Request) -> httpx.Response:
        ids = [int(i) for i in json.loads(request.content)["filter"]["product_id"]]
        items = [{"product_id": pid, "acquiring": float(D(self.prices[pid]["price"]) * D("0.015")),
                  "price": {**self.prices[pid], "currency_code": "RUB"}, "commissions": {"sales_percent_fbo": 38}}
                 for pid in ids if pid in self.prices]
        return httpx.Response(200, json={"items": items, "cursor": "", "total_items": len(items)})

    def _import(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.imports.append(body)
        for p in body["prices"]:
            self.prices[p["product_id"]]["price"] = p["price"]
            if "old_price" in p:
                self.prices[p["product_id"]]["old_price"] = p["old_price"]
        return httpx.Response(200, json={"result": [{"product_id": p["product_id"], "offer_id": "", "updated": True,
                                                     "errors": []} for p in body["prices"]]})

    def _update(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.writes.append(("update", body))
        action, ok, rejected = body["action_id"], [], []
        for p in body["products"]:
            pid = int(p["product_id"])
            if (action, pid) in self.reject:
                rejected.append({"product_id": pid, "reason": "товар не подходит под условия акции"})
                continue
            self.members.setdefault(action, {})[pid] = p["action_price"]["amount"]
            ok.append(str(pid))
        return httpx.Response(200, json={"active_product_ids": ok, "deactivated_product_ids": [],
                                         "rejected": rejected, "warnings": []})

    def _deactivate(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.writes.append(("deactivate", body))
        for pid in body["product_ids"]:
            self.members.get(body["action_id"], {}).pop(int(pid), None)
        return httpx.Response(200, json={"product_ids": body["product_ids"]})


@pytest.fixture(autouse=True)
async def foreign_keys(sessions):
    """Внешние ключи — как в Postgres: SQLite по умолчанию их не проверяет, и ошибка порядка записи (ступени раньше
    версии) прошла тесты, а на Postgres сохранение плана падало (проверка в браузере 02.12.2026)."""
    async with sessions() as db:
        await db.execute(text("PRAGMA foreign_keys=ON"))


@pytest.fixture
def ozon(monkeypatch):
    monkeypatch.setattr(client_mod, "NETWORK_BACKOFF", (0, 0, 0))
    monkeypatch.setattr(client_mod, "SERVER_RETRY_DELAY", 0)
    with respx.mock(base_url=settings.OZON_API_URL, assert_all_called=False) as mock:
        yield LadderOzon(mock)


async def sync(sessions, user_id) -> None:
    async with sessions() as db, OzonClient("1234567", API_KEY) as client:
        await sync_mod.sync_promotions(db, user_id, client)


async def ready(sessions, client, tokens, ozon) -> dict:
    """Товары 2001, 2002 по 900 ₽ (зачёркнутая 1 200) и 2003 по 450 ₽ (зачёркнутая 460); комиссия 38 %, эквайринг
    1,5 %, себестоимость 164 ₽ × 1,22, логистика 30 ₽ — по продажам 2001."""
    user_id = await user_id_of(client, tokens)
    now = datetime.now(UTC)
    async with sessions() as db:
        ids = {}
        for pid, offer in OFFERS.items():
            p = Product(user_id=user_id, ozon_product_id=pid, ozon_sku=900_000 + pid, offer_id=offer,
                        name=f"Подшипник {offer}", synced_at=now)
            db.add(p)
            await db.flush()
            pr = ozon.prices[pid]
            db.add(ProductPrice(product_id=p.id, snapshot_at=now, price=D(pr["price"]), old_price=D(pr["old_price"]),
                                min_price=D(0), commission_pct=D(38), acquiring=D(pr["price"]) * D("0.015")))
            ids[pid] = p
        db.add(ApiCredential(user_id=user_id, label="k", client_id="1234567", api_key_encrypted=encrypt(API_KEY),
                             is_active=True, expires_at=now + timedelta(days=60)))
        await add_sales(db, user_id, ids[2001], today_msk() - timedelta(days=1), logistics=D(30))
        await db.commit()
    for offer in OFFERS.values():
        r = await client.put(f"/api/v1/costs/{offer}", json={"cost_price": "164", "vat_multiplier": "1.22"},
                             headers=auth(tokens))
        assert r.status_code == 200, r.text
    await sync(sessions, user_id)
    async with sessions() as db:
        from app.models.promotion import Promotion
        promos = {p.ozon_action_id: str(p.id) for p in (await db.execute(
            select(Promotion).where(Promotion.user_id == user_id))).scalars()}
    return {"user_id": user_id, "p": {k: str(v.id) for k, v in ids.items()}, "promo": promos}


def by_promo(plan: dict, env: dict) -> dict[int, dict]:
    back = {v: k for k, v in env["promo"].items()}
    return {back[s["promotion_id"]]: s for s in plan["steps"]}


def todo_of(plan: dict, env: dict) -> dict[tuple[str, int | None], dict]:
    back = {v: k for k, v in env["promo"].items()}
    return {(t["kind"], back.get(t["promotion_id"])): t for t in plan["todo"]}


async def get_plan(client, tokens, env, pid=2001) -> dict:
    r = await client.get(f"{L}/products/{env['p'][pid]}", headers=auth(tokens))
    assert r.status_code == 200, r.text
    return r.json()


async def save(client, tokens, env, actions, pid=2001) -> dict:
    r = await client.post(f"{L}/products/{env['p'][pid]}/save",
                          json={"steps": [{"promotion_id": env["promo"][a]} for a in actions]}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    return r.json()


async def preview(client, tokens, env, items) -> dict:
    body = {"items": [{"product_id": env["p"][pid], "kind": kind, "promotion_id": env["promo"].get(a)}
                      for pid, kind, a in items]}
    r = await client.post(f"{L}/actions/preview", json=body, headers=auth(tokens))
    assert r.status_code == 200, r.text
    return r.json()


async def apply(client, tokens, batch_id, **kw):
    return await client.post(f"{L}/actions/apply", json={"batch_id": batch_id, **kw}, headers=auth(tokens))


async def test_recommendation_plan_and_versions(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    plan = await get_plan(client, tokens, env)
    th = plan["thresholds"]
    assert plan["recommended"] and not plan["has_ladder"] and plan["problem"] is None
    # якорь — цель якоря (Ozon разрешает 800), усиливающая — потолок Ozon 500; F (400) — ниже границы, не в плане
    steps = by_promo(plan, env)
    assert set(steps) == {A, B}
    assert (steps[A]["role"], steps[A]["price"], steps[A]["binding"]) == ("anchor", th["anchor"], "anchor_goal")
    assert (steps[B]["role"], D(steps[B]["price"]), steps[B]["binding"]) == ("booster", D(500), "ozon")
    assert D(th["floor"]) < D(500) < D(th["target"]) and steps[B]["status"] == "below_target"
    assert {p["title"]: p["in_plan"] for p in plan["promos"]} == {
        "Распродажа недели": True, "Скидка дня": True, "Последний шанс": False, "Скидка на сток": False}
    todo = todo_of(plan, env)
    # G (450 — ниже якоря) — поднять цену в акции до цели якоря: Ozon разрешает 880, не выходим
    assert todo[("update", G)]["price"] == th["anchor"] and todo[("update", G)]["deep"]
    assert todo[("join", A)]["deadline"].startswith(iso(4)[:16])  # срок входа — заморозка
    assert ("join", B) in todo and not any(k[1] == F for k in todo)
    # лента: сейчас G 450 → после «Что сделать» — цель якоря
    assert D(plan["now_price"]) == D(450) and D(plan["timeline"][0]["price"]) == D(th["anchor"])

    over = (await client.get(L, params={"tab": "can_start"}, headers=auth(tokens))).json()
    # 2002 — тоже кандидат в A; у 2001 больше действий — он первым
    assert [i["product"]["offer_id"] for i in over["items"]] == ["LAD-6001", "LAD-6002"]
    assert over["counts"]["active"] == 0

    # своя выборка без сохранения: F — «нельзя: ниже границы»
    r = await client.post(f"{L}/products/{env['p'][2001]}/calculate",
                          json={"steps": [{"promotion_id": env["promo"][F]}]}, headers=auth(tokens))
    f = r.json()["steps"][0]
    assert f["status"] == "forbidden" and "ниже нижней границы" in f["warnings"][0]

    first = await save(client, tokens, env, [A, B])
    assert first["has_ladder"] and first["version_no"] == 1 and not first["recommended"] and first["stale"] == []
    second = await save(client, tokens, env, [A, B])
    assert second["version_no"] == 2
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(PromoLadder)) == 1  # одна лесенка, две версии
        reasons = [v.reason for v in (await db.execute(select(PromoLadderVersion).order_by(PromoLadderVersion.no)))
                   .scalars()]
    assert reasons == ["created", "recalculated"]
    hist = (await client.get(f"{L}/products/{env['p'][2001]}/history", headers=auth(tokens))).json()
    assert [v["no"] for v in hist["versions"]] == [2, 1]
    over = (await client.get(L, params={"tab": "active"}, headers=auth(tokens))).json()
    assert over["counts"]["active"] == 1 and over["items"][0]["version_no"] == 2

    # закрыть: история остаётся, новая лесенка — с версии 1
    closed = (await client.post(f"{L}/products/{env['p'][2001]}/close", json={}, headers=auth(tokens))).json()
    assert not closed["has_ladder"] and closed["recommended"]
    again = await save(client, tokens, env, [A])
    assert again["version_no"] == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(PromoLadder)) == 2


async def test_preview_then_apply_exactly_once(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    plan = await save(client, tokens, env, [A, B])
    anchor = plan["thresholds"]["anchor"]
    pv = await preview(client, tokens, env, [(2001, "join", A)])
    [item] = pv["items"]
    assert (item["status"], item["errors"], pv["applicable"], pv["confirmation"]) == ("preview", [], 1, None)
    assert ozon.writes == []  # предпросмотр в Ozon ничего не меняет

    r = await apply(client, tokens, pv["batch_id"])
    assert r.status_code == 200, r.text
    assert [(i["status"], i["message"]) for i in r.json()["items"]] == [
        ("applied", f"Товар добавлен в акцию по {anchor.replace('.', ',')} ₽.")]
    assert ozon.writes == [("update", {"action_id": A, "products": [
        {"product_id": 2001, "action_price": {"amount": anchor, "currency": "RUB"}, "stock": "2"}]})]
    # тот же список ещё раз — нечего отправлять, в Ozon больше ничего не уходит
    r = await apply(client, tokens, pv["batch_id"])
    assert r.status_code == 409 and len(ozon.writes) == 1
    async with sessions() as db:
        rows = (await db.execute(select(PromotionProduct).where(
            PromotionProduct.promotion_id == uuid.UUID(env["promo"][A]), PromotionProduct.left_at.is_(None),
            PromotionProduct.product_id == uuid.UUID(env["p"][2001])))).scalars()
        assert [(r.is_active, r.action_price) for r in rows] == [(True, D(anchor))]
        log = (await db.execute(select(AuditLog).where(AuditLog.entity_type == "promotion_product"))).scalars().all()
        assert [(a.action, a.status) for a in log] == [("promotion.join", "applied")]
    # вход сделан — в «Что сделать» его больше нет, план не устарел (участие по плановой цене)
    plan = await get_plan(client, tokens, env)
    assert ("join", A) not in todo_of(plan, env) and plan["stale"] == []


async def test_stale_plan_blocks_sending(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    ozon.max_price[A][2001] = "790"  # Ozon поменял цену входа, синхронизация её загрузила
    await sync(sessions, env["user_id"])
    plan = await get_plan(client, tokens, env)
    assert any("цена входа: было 800 ₽, стало 790 ₽" in s for s in plan["stale"])
    pv = await preview(client, tokens, env, [(2001, "join", A)])
    assert pv["items"][0]["status"] == "blocked" and pv["items"][0]["errors"][0].startswith("План устарел")
    assert pv["applicable"] == 0
    assert (await apply(client, tokens, pv["batch_id"])).status_code == 409
    # пересчитали и сохранили — снова можно; план старше суток — опять устарел
    await save(client, tokens, env, [A, B])
    async with sessions() as db:
        v = (await db.execute(select(PromoLadderVersion).order_by(PromoLadderVersion.no.desc()))).scalars().first()
        v.created_at = datetime.now(UTC) - timedelta(hours=25)
        await db.commit()
    plan = await get_plan(client, tokens, env)
    assert any("больше суток назад" in s for s in plan["stale"])


async def test_ozon_differs_from_service(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    ozon.max_price[B][2001] = "480"  # в Ozon уже не так, а синхронизации ещё не было
    pv = await preview(client, tokens, env, [(2001, "join", B)])
    assert pv["items"][0]["status"] == "blocked" and "В Ozon данные не такие" in pv["items"][0]["errors"][0]
    assert "цена входа: в сервисе 500 ₽, в Ozon 480 ₽" in pv["items"][0]["errors"][0]
    # предпросмотр прошёл, а перед отправкой Ozon изменился — не отправляем
    ozon.max_price[B][2001] = "500"
    pv = await preview(client, tokens, env, [(2001, "join", B)])
    assert pv["items"][0]["status"] == "preview"
    ozon.prices[2001]["price"] = "910"
    r = (await apply(client, tokens, pv["batch_id"])).json()
    assert r["items"][0]["status"] == "stale" and "Цена без скидок" in r["items"][0]["message"]
    assert ozon.writes == []


async def test_partial_failure_and_dependent_skip(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    await save(client, tokens, env, [A], pid=2002)
    ozon.reject.add((A, 2001))
    pv = await preview(client, tokens, env, [(2001, "join", A), (2001, "join", B), (2002, "join", A)])
    assert pv["applicable"] == 3
    r = (await apply(client, tokens, pv["batch_id"])).json()
    got = [(i["status"], i["message"]) for i in r["items"]]
    assert got[0] == ("rejected", "Ozon не добавил товар в акцию: товар не подходит под условия акции.")
    assert got[1] == ("skipped", "Не отправлено: предыдущее действие этого товара не прошло.")
    assert got[2][0] == "applied"
    assert r["counts"] == {"rejected": 1, "skipped": 1, "applied": 1}
    assert [(w[1]["action_id"], w[1]["products"][0]["product_id"]) for w in ozon.writes] == [(A, 2001), (A, 2002)]


async def test_raise_price_inside_outside_action(sessions, client, tokens, ozon):
    ozon.actions[G]["title"] = "Весенняя скидка"  # своя цена в акции: в бустингах лесенка цену не отправляет (9.2b)
    env = await ready(sessions, client, tokens, ozon)
    plan = await save(client, tokens, env, [A, B])
    pv = await preview(client, tokens, env, [(2001, "update", G)])
    assert pv["items"][0]["status"] == "preview", pv["items"][0]["errors"]
    r = (await apply(client, tokens, pv["batch_id"])).json()
    assert r["items"][0]["status"] == "applied"
    assert ozon.members[G][2001] == plan["thresholds"]["anchor"]  # подняли цену в акции, не выходя
    plan = await get_plan(client, tokens, env)
    assert ("update", G) not in todo_of(plan, env)


async def test_long_list_needs_confirmation(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    batch = uuid.uuid4()
    now = datetime.now(UTC)
    async with sessions() as db:
        for no in range(1, 12):  # 11 действий — больше 10: нужна галочка
            db.add(PromoLadderAction(
                user_id=env["user_id"], product_id=uuid.UUID(env["p"][2001]), batch_id=batch, batch_no=no,
                kind="join", promotion_id=uuid.UUID(env["promo"][A]), title="Войти", created_at=now,
                expires_at=now + timedelta(minutes=15), status="preview", price=D(500)))
        await db.commit()
    r = await apply(client, tokens, str(batch))
    assert r.status_code == 400 and "подтвердите, что проверили список" in r.json()["detail"]
    assert ozon.writes == []


async def test_protective_raise_with_old_price(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    plan = await get_plan(client, tokens, env, pid=2003)
    th = plan["thresholds"]
    assert D(450) < D(th["floor"])  # без акций — ниже границы: защита
    target = (D(th["target"]) * D("1.1")).quantize(D(1), ROUND_CEILING)
    step = (D(450) * D("1.03")).quantize(D("0.01"), ROUND_HALF_UP)  # 463,50 — не ниже зачёркнутой 460
    old = (target * D(460) / D(450)).quantize(D(1), ROUND_CEILING)
    raise_ = todo_of(plan, env)[("raise", None)]
    assert (D(raise_["price"]), D(raise_["old_price"]), raise_["step_no"], raise_["ready"]) == (step, old, 1, True)
    assert D(th["raise_target"]) == target

    pv = await preview(client, tokens, env, [(2003, "raise", None)])
    assert pv["items"][0]["status"] == "preview", pv["items"][0]["errors"]
    r = (await apply(client, tokens, pv["batch_id"])).json()
    assert r["items"][0]["status"] == "applied", r["items"][0]["message"]
    assert ozon.imports == [{"prices": [{"product_id": 2003, "price": f"{step:.2f}", "currency_code": "RUB",
                                         "old_price": f"{old:.2f}"}]}]
    # следующий шаг — не раньше чем через 3 дня
    plan = await get_plan(client, tokens, env, pid=2003)
    nxt = todo_of(plan, env)[("raise", None)]
    assert (nxt["step_no"], nxt["ready"], nxt["old_price"]) == (2, False, None)
    pv = await preview(client, tokens, env, [(2003, "raise", None)])
    assert pv["items"][0]["status"] == "blocked" and "не раньше" in pv["items"][0]["errors"][0]


async def test_reminders_in_notifications(sessions, client, tokens, ozon):
    ozon.actions[G]["title"] = "Весенняя скидка"  # своя цена в акции (9.2b)
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    async with sessions() as db:
        await anomalies.detect(db, env["user_id"], only=("ladder",))
        rows = (await db.execute(select(Anomaly).where(Anomaly.type == "promo_ladder",
                                                       Anomaly.resolved_at.is_(None)))).scalars().all()
    kinds = sorted(a.details["kind"] for a in rows)
    assert kinds == ["join", "join", "update"]
    r = (await client.get("/api/v1/anomalies", params={"section": "ladder"}, headers=auth(tokens))).json()
    assert {i["link"] for i in r["items"]} == {f"/dashboard/products/promotions/ladder?product={env['p'][2001]}"}
    assert any(i["title"].startswith("Подшипник LAD-6001: Поднять цену в «Весенняя скидка»") for i in r["items"])
    # лесенку закрыли — напоминания уходят
    await client.post(f"{L}/products/{env['p'][2001]}/close", json={}, headers=auth(tokens))
    async with sessions() as db:
        await anomalies.detect(db, env["user_id"], only=("ladder",))
        assert await db.scalar(select(func.count()).select_from(Anomaly).where(
            Anomaly.type == "promo_ladder", Anomaly.resolved_at.is_(None))) == 0


async def test_other_store_sees_nothing(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A])
    other = {"email": "other@example.com", "password": "strongpass1", "full_name": "Другой"}
    await client.post("/api/v1/auth/register", json=other)
    tok = (await client.post("/api/v1/auth/login", json={"email": other["email"], "password": other["password"]})).json()
    assert (await client.get(f"{L}/products/{env['p'][2001]}", headers=auth(tok))).status_code == 404
    assert (await client.get(L, headers=auth(tok))).json()["items"] == []
    r = await client.post(f"{L}/actions/preview", json={"items": [
        {"product_id": env["p"][2001], "kind": "join", "promotion_id": env["promo"][A]}]}, headers=auth(tok))
    assert r.status_code == 404


async def test_settings_change_makes_plan_stale(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    r = await client.put(f"{L}/settings", json={"anchor_pct": "5"}, headers=auth(tokens))
    assert r.status_code == 200 and D(r.json()["anchor_pct"]) == 5
    assert (await client.put(f"{L}/settings", json={"raise_step_pct": "25"}, headers=auth(tokens))).status_code == 400
    plan = await get_plan(client, tokens, env)
    assert "Изменились настройки лесенки." in plan["stale"]


async def test_service_load_skips_ended_and_finds_products(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    async with sessions() as db:
        ctx = await svc.load(db, env["user_id"])
    assert {d.product.offer_id for d in ctx.products.values()} == {"LAD-6001", "LAD-6002"}  # 2003 — без акций


async def test_ozon_added_product_to_plan_action_makes_plan_stale(sessions, client, tokens, ozon):
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    ozon.members[B] = {2001: "470"}  # Ozon сам добавил товар в «Скидку дня» по 470, по плану — 500
    ozon.extra[(B, 2001)] = {"add_mode": "AUTO"}  # автодобавление Ozon — не вход продавца
    await sync(sessions, env["user_id"])
    plan = await get_plan(client, tokens, env)
    assert any("«Скидка дня», участие: было не участвует, стало участвует" in s for s in plan["stale"])
    # а вход по плану (по цене ступени) план не «старит» — см. test_preview_then_apply_exactly_once


async def test_step_done_in_ozon_cabinet_is_kept(sessions, client, tokens, ozon):
    """Правка 10.12: владелец сам вошёл в акцию в кабинете Ozon по другой цене — ступень выполнена по цене в Ozon,
    план не устарел, сервис не предлагает «исправить» цену, следующая ступень держит цену сохранённого плана."""
    env = await ready(sessions, client, tokens, ozon)
    saved = by_promo(await save(client, tokens, env, [A, B]), env)
    a, b = D(saved[A]["price"]), D(saved[B]["price"])
    mine = a - 3  # в кабинете поставил на 3 ₽ ниже, чем по плану
    assert mine > b
    ozon.members[A] = {2001: str(mine)}
    await sync(sessions, env["user_id"])
    plan = await get_plan(client, tokens, env)
    steps, todo = by_promo(plan, env), todo_of(plan, env)
    assert plan["stale"] == [], plan["stale"]
    assert D(steps[A]["price"]) == mine and steps[A]["binding"] == "done" and steps[A]["participating"]
    assert D(steps[B]["price"]) == b and steps[B]["binding"] == "plan"  # следующая ступень не пересчитана
    assert ("join", A) not in todo and ("update", A) not in todo  # сделано — ни входа, ни «изменить цену»
    assert ("join", B) in todo


async def test_early_join_warns_not_blocks(sessions, client, tokens, ozon):
    """Правка 09.12: якорь и усиливающая идут внахлёст и уже начались — вход в усиливающую по лесенке через 3 дня.
    «Можно отправить» его не считает, но отправить раньше можно: предпросмотр предупреждает, что лесенка сократится."""
    ozon.actions[A] |= {"date_start": iso(-2), "date_end": iso(8), "freeze_date": ""}
    ozon.actions[B] |= {"date_start": iso(-1), "date_end": iso(6)}
    env = await ready(sessions, client, tokens, ozon)
    plan = await save(client, tokens, env, [A, B])
    steps, todo = by_promo(plan, env), todo_of(plan, env)
    assert steps[A]["enter_day"] == today_msk().isoformat()
    assert steps[B]["enter_day"] == (today_msk() + timedelta(days=3)).isoformat() == steps[B]["send_from"]
    assert todo[("join", A)]["ready"] and not todo[("join", B)]["ready"] and todo[("join", B)]["enter_from"]
    # цена B (500) — цена покупателя с дня ступени, а не с начала акции
    assert steps[B]["visible"][0]["start"] == (today_msk() + timedelta(days=3)).isoformat()

    pv = await preview(client, tokens, env, [(2001, "join", B)])
    [item] = pv["items"]
    assert item["status"] == "preview" and item["errors"] == [], item
    early = next(w for w in item["warnings"] if w.startswith("Рано"))
    assert f"входить с {today_msk() + timedelta(days=3):%d.%m}" in early and "не успеют продержаться" in early
    assert f"увидит 500 ₽ уже с {today_msk():%d.%m}" in early  # B уже идёт — цена сразу, с сегодня
    title_a = steps[A]["title"]
    assert f"(«{title_a}» " in early and early.count("«") == 1, early  # только якорь этого цикла
    assert ozon.writes == []


async def test_mark_done_in_cabinet_checks_ozon(sessions, client, tokens, ozon, no_celery):
    """Правка 10.12: «Уже сделал в Ozon» — сервис сверяет действие со свежими данными Ozon. Ozon подтвердил — запись
    «сделано в кабинете» и загрузка акций; не подтвердил — ничего не записано, понятная причина. В Ozon — ничего."""
    env = await ready(sessions, client, tokens, ozon)
    await save(client, tokens, env, [A, B])
    body = {"product_id": env["p"][2001], "kind": "join", "promotion_id": env["promo"][A]}

    # ещё не вошёл: Ozon не показывает — не засчитано
    r = await client.post(f"{L}/actions/done", json=body, headers=auth(tokens))
    assert r.status_code == 200, r.text
    assert r.json()["done"] is False and "пока не показывает" in r.json()["message"]
    assert r.json()["sync"] == [] and no_celery == []

    # вошёл в кабинете (сервис ещё не загружал акции) — Ozon подтверждает
    ozon.members[A] = {2001: "1000"}
    r = await client.post(f"{L}/actions/done", json=body, headers=auth(tokens))
    res = r.json()
    assert r.status_code == 200 and res["done"] is True, r.text
    assert "в акции" in res["message"] and res["sync"] == ["promotions"]
    assert [q[0] for q in no_celery] == ["promotions"]
    assert ozon.writes == []
    async with sessions() as s:
        rows = (await s.execute(select(PromoLadderAction).where(PromoLadderAction.status == "outside"))).scalars().all()
    assert len(rows) == 1 and rows[0].kind == "join" and rows[0].message.startswith("Сделано в кабинете Ozon")
    async with sessions() as s:
        logged = (await s.execute(select(AuditLog).where(AuditLog.path == f"{L}/actions/done"))).scalars().all()
    assert len(logged) == 2  # журнал — и проверка, и отметка

    # после загрузки акций действие уходит из «Что сделать»
    await sync(sessions, env["user_id"])
    todo = todo_of(await get_plan(client, tokens, env), env)
    assert ("join", A) not in todo and ("update", A) not in todo

    # действия больше нет — второй раз не отметить
    r = await client.post(f"{L}/actions/done", json=body, headers=auth(tokens))
    assert r.status_code == 409 and "обновите страницу" in r.json()["detail"]


def test_done_in_ozon_by_kind():
    """Что считается сделанным: вход — товар в акции; цена в акции — ровно по плану; выход — не в акции; подъём — цена
    без скидок не ниже шага."""
    j = svc.lad.Todo(svc.lad.JOIN, "a", "Войти", "", price=D(500))
    u = svc.lad.Todo(svc.lad.UPDATE, "a", "Изменить цену", "", price=D(1540))
    lv = svc.lad.Todo(svc.lad.LEAVE, "a", "Выйти", "")
    rs = svc.lad.Todo(svc.lad.RAISE, None, "Поднять", "", price=D(1700))
    inside = {"price": "1586.00", "promo": {"participating": True, "price": "1586.00"}}
    out = {"price": "1586.00", "promo": {"participating": False, "price": None}}
    assert svc.done_in_ozon(j, "Распродажа", inside)[0] and not svc.done_in_ozon(j, "Распродажа", out)[0]
    ok, why = svc.done_in_ozon(u, "Бустинг", inside)
    assert not ok and "1 586" in why and "1 540" in why and "своей ценой ступени" in why
    assert svc.done_in_ozon(u, "Бустинг", {"promo": {"participating": True, "price": "1540.00"}})[0]
    assert svc.done_in_ozon(lv, "Б", out)[0] and svc.done_in_ozon(lv, "Б", {"promo": None})[0]
    assert not svc.done_in_ozon(lv, "Б", inside)[0]
    assert not svc.done_in_ozon(rs, "", inside)[0] and svc.done_in_ozon(rs, "", {"price": "1700.00"})[0]


async def test_mark_done_other_store(sessions, client, tokens, ozon):
    """Чужой товар не отметить."""
    env = await ready(sessions, client, tokens, ozon)
    body = {"product_id": str(uuid.uuid4()), "kind": "join", "promotion_id": env["promo"][A]}
    r = await client.post(f"{L}/actions/done", json=body, headers=auth(tokens))
    assert r.status_code == 404


async def test_own_days_saved_with_plan(sessions, client, tokens, ozon):
    """Правка 10.12: свой срок ступени уходит в расчёт и хранится в версии плана; у ступеней — «войти» и «выйти»."""
    env = await ready(sessions, client, tokens, ozon)
    body = {"steps": [{"promotion_id": env["promo"][A]}, {"promotion_id": env["promo"][B], "days": 2}]}
    calc = (await client.post(f"{L}/products/{env['p'][2001]}/calculate", json=body, headers=auth(tokens))).json()
    st = by_promo(calc, env)
    assert st[B]["days"] == 2 and st[A]["days"] is None
    assert st[A]["exit_day"] is not None and st[A]["exit_day"] < st[B]["enter_day"]
    r = await client.post(f"{L}/products/{env['p'][2001]}/save", json=body, headers=auth(tokens))
    assert r.status_code == 200, r.text
    again = by_promo(await get_plan(client, tokens, env), env)
    assert again[B]["days"] == 2 and again[B]["exit_day"] == st[B]["exit_day"]
    todo = todo_of(await get_plan(client, tokens, env), env)
    assert todo[("join", A)]["exit_day"] == st[A]["exit_day"]
    bad = await client.post(f"{L}/products/{env['p'][2001]}/calculate",
                            json={"steps": [{"promotion_id": env["promo"][A], "days": 0}]}, headers=auth(tokens))
    assert bad.status_code == 400  # проверка данных — единый формат ошибок проекта

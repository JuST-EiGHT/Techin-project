"""Цена для покупателя и СПП (шаг 4.3b): разбор ответа Ozon, снимки только при изменении, СПП, поля в таблицах,
блок на странице товара. Расчёты (маржа, минимальная цена, прибыль) от цены для покупателя не зависят."""
import copy
import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.core.config import settings
from app.engine.customer_price import Point, Spp, by_day, history, spp
from app.integrations.ozon.client import OzonClient
from app.models.customer_price import CustomerPrice
from app.models.product import Product, ProductPrice
from app.models.sync_run import SUCCESS
from app.services.sync import customer_prices as cp_sync
from app.services.sync import products as sync_mod
from app.services.sync import runner
from app.services.sync.finance import today_msk
from tests import test_discounts as td
from tests import test_price_updater as tpu
from tests import test_sync_products as tsp
from tests.test_price_updater import (
    ozon,  # noqa: F401 — фикстура фейкового Ozon для цен
)
from tests.test_pricing import auth, seed, user_id_of


# ── СПП и дни — чистые функции ──
def test_spp():
    assert spp(D(540), D("232.20")) == Spp(57)  # (540 − 232,2) / 540 = 57 %
    assert spp(D(1000), D(1000)) == Spp(0)  # ровно равные — 0 %, а не «нет данных»
    assert spp(D(1000), D(995)) == Spp(1)  # 0,5 % — вверх до целого
    assert spp(D(1000), D(1200)) == Spp(None, higher=True)  # выше вашей — не «отрицательная скидка»
    for price, customer in ((None, D(500)), (D(500), None), (D(0), D(100)), (D(500), D(0))):
        assert spp(price, customer) == Spp(None)  # нет данных — нет СПП, не 0


def test_days_carry_forward_and_gaps():
    d = date(2026, 12, 1)
    pts = [Point(d + timedelta(days=1), D(500)), Point(d + timedelta(days=3), None), Point(d + timedelta(days=4), D(480))]
    days = by_day(pts, d, d + timedelta(days=5))
    # до первого снимка и после «цены нет» — нет данных (None), а не 0; цена держится до следующего снимка
    assert list(days.values()) == [None, D(500), D(500), None, D(480), D(480)]
    rows = history([Point(d - timedelta(days=10), D(1000))], pts, d, d + timedelta(days=2))
    assert [(r["price"], r["customer_price"], r["spp_pct"]) for r in rows] == [
        (D(1000), None, None), (D(1000), D(500), 50), (D(1000), D(500), 50)]


# ── разбор ответа /v1/product/prices/details ──
def test_parse_fields_present_missing_empty():
    full = cp_sync.attrs({"sku": 1, "customer_price": {"amount": "232.20", "currency": "RUB"},
                          "price": {"amount": "540.00", "currency": "RUB"}, "discount_percent": 0.57, "other": 1})
    assert (full["customer_price"], full["currency"], full["price_limit"]) == (D("232.20"), "RUB", D("540.00"))
    assert full["raw"] == {"customer_price": {"amount": "232.20", "currency": "RUB"},
                           "price": {"amount": "540.00", "currency": "RUB"}, "discount_percent": 0.57}
    empty = cp_sync.attrs({"sku": 1, "customer_price": {}, "price": {"amount": "2150"}})
    assert (empty["customer_price"], empty["currency"], empty["price_limit"]) == (None, None, D(2150))
    nothing = cp_sync.attrs({"sku": 1})
    assert (nothing["customer_price"], nothing["price_limit"], nothing["raw"]) == (None, None, {})
    zero = cp_sync.attrs({"sku": 1, "customer_price": {"amount": "0", "currency": "RUB"}})
    assert zero["customer_price"] is None  # 0 от Ozon — нет данных, а не бесплатный товар


# ── синхронизация ──
@pytest.fixture
def sync_ozon(monkeypatch):
    monkeypatch.setattr(sync_mod, "LIST_LIMIT", 2)
    with respx.mock(base_url=settings.OZON_API_URL, assert_all_called=False) as mock:
        yield tsp.FakeOzon(mock)


async def customer_rows(sessions, user_id) -> dict[int, list[CustomerPrice]]:
    async with sessions() as db:
        rows = (await db.execute(select(CustomerPrice, Product.ozon_sku).join(Product).where(Product.user_id == user_id)
                                 .order_by(CustomerPrice.snapshot_at))).all()
    out: dict[int, list[CustomerPrice]] = {}
    for snap, sku in rows:
        out.setdefault(sku, []).append(snap)
    return out


async def run_details(sessions, user_id) -> cp_sync.CustomerPriceStats:
    async with sessions() as db, OzonClient("1234567", tsp.API_KEY) as client:
        return await cp_sync.sync_customer_prices(db, user_id, client)


async def test_sync_snapshot_only_on_change(sessions, sync_ozon):
    user_id = await tsp.make_user(sessions)
    run = await runner.run_sync("products", user_id, sessions)
    assert run.status == SUCCESS and run.stats["customer_prices"]["snapshots"] == 2
    sent = sorted(s for body in sync_ozon.calls["details"] for s in body["skus"])
    assert sent == ["900001001", "900001002", "900001003", "900001004"]  # строками int64, архивные — тоже
    rows = await customer_rows(sessions, user_id)
    assert rows[900001001][0].customer_price == D("232.20") and rows[900001001][0].price_limit == D("540.00")
    assert rows[900001001][0].raw["discount_percent"] == 0.57  # исходное значение сохранено, но не используется
    assert rows[900001002][0].customer_price is None and rows[900001002][0].price_limit == D("2150.00")
    assert 900001003 not in rows  # Ozon не прислал строку — снимка нет (нет данных)

    # повторно без изменений — ничего не добавляется
    assert (await run_details(sessions, user_id)).snapshots == 0
    assert sum(map(len, (await customer_rows(sessions, user_id)).values())) == 2

    # цена для покупателя изменилась — новая строка, старая не тронута
    changed = copy.deepcopy(sync_ozon.details)
    changed["prices"][0]["customer_price"]["amount"] = "245.00"
    sync_ozon.details = changed
    assert (await run_details(sessions, user_id)).snapshots == 1
    rows = await customer_rows(sessions, user_id)
    assert [r.customer_price for r in rows[900001001]] == [D("232.20"), D("245.00")]

    # цена пропала после того, как была, — это факт: новая запись «нет цены», не 0
    sync_ozon.details = {"prices": [{"sku": 900001001, "customer_price": {}, "price": {"amount": "540.00"}}]}
    assert (await run_details(sessions, user_id)).snapshots == 1
    assert (await customer_rows(sessions, user_id))[900001001][-1].customer_price is None


async def test_batches_of_1000(sessions, sync_ozon, monkeypatch):
    monkeypatch.setattr(cp_sync, "SKU_BATCH", 2)
    user_id = await tsp.make_user(sessions)
    await tsp.sync(sessions, user_id)
    stats = await run_details(sessions, user_id)
    assert stats.requested == 4 and stats.received == 2
    assert [len(b["skus"]) for b in sync_ozon.calls["details"]] == [2, 2]


async def test_no_premium_pro_does_not_break_products(sessions, sync_ozon):
    user_id = await tsp.make_user(sessions)
    sync_ozon.details_error = httpx.Response(403, json={"code": 7, "message": "Premium Pro subscription required"})
    run = await runner.run_sync("products", user_id, sessions)
    assert run.status == SUCCESS and run.stats["created"] == 4  # товары и цены загрузились
    assert "Premium Pro" in run.stats["customer_prices_error"]
    assert not await customer_rows(sessions, user_id)
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ProductPrice)) == 3  # как без шага 4.3b

    sync_ozon.details_error = httpx.Response(500, json={"message": "internal"})
    run = await runner.run_sync("products", user_id, sessions)
    assert run.status == SUCCESS and run.stats["customer_prices_error"].startswith("Цена для покупателя не загружена")


# ── поля в таблицах и на странице товара ──
async def add_customer(sessions, product_id: uuid.UUID, price: str | None, days_ago: int = 0, limit: str | None = None):
    async with sessions() as db:
        db.add(CustomerPrice(product_id=product_id, snapshot_at=datetime.now(UTC) - timedelta(days=days_ago),
                             customer_price=D(price) if price else None, currency="RUB" if price else None,
                             price_limit=D(limit) if limit else None, raw={}))
        await db.commit()


async def test_tables_show_customer_price_and_spp(client, tokens, sessions):
    p = await seed(sessions, await user_id_of(client, tokens))
    await add_customer(sessions, p["A"].id, "258")  # ваша 600 → СПП 57 %
    await add_customer(sessions, p["B"].id, "450")  # выше вашей 400 — «—»
    await add_customer(sessions, p["C"].id, "1000")  # равна — 0 %

    items = {i["offer_id"]: i for i in (await client.get("/api/v1/products", headers=auth(tokens))).json()["items"]}
    assert (D(items["ART-A"]["customer_price"]), items["ART-A"]["spp_pct"]) == (D(258), 57)
    assert items["ART-A"]["customer_price_at"] is not None
    assert (items["ART-B"]["spp_pct"], items["ART-B"]["spp_higher"]) == (None, True)
    assert items["ART-C"]["spp_pct"] == 0
    assert (items["ART-D"]["customer_price"], items["ART-D"]["spp_pct"]) == (None, None)  # нет данных — не 0

    r = await client.get("/api/v1/products", params={"sort": "customer_price", "order": "desc"}, headers=auth(tokens))
    order = [i["offer_id"] for i in r.json()["items"]]
    assert order[:3] == ["ART-C", "ART-B", "ART-A"] and set(order[3:]) == {"ART-D", "ART-E"}  # нет данных — в конце

    rows = list(csv.reader(io.StringIO((await client.get("/api/v1/products/export", headers=auth(tokens))).text.lstrip("﻿")),
                           delimiter=";"))
    head = rows[0]
    a = next(r for r in rows if "ART-A" in r)
    assert a[head.index("Цена для покупателя, руб.")].replace(",", ".") in ("258", "258.00") and a[head.index("СПП, %")] == "57"

    prices = {i["offer_id"]: i for i in (await client.get("/api/v1/price", headers=auth(tokens))).json()["items"]}
    assert (D(prices["ART-A"]["customer_price"]), prices["ART-A"]["spp_pct"]) == (D(258), 57)
    r = await client.get("/api/v1/price", params={"sort": "customer_price"}, headers=auth(tokens))
    assert r.status_code == 200 and r.json()["items"][0]["offer_id"] == "ART-A"

    promo_id = (await client.get("/api/v1/promotions", headers=auth(tokens))).json()[0]["id"]
    promo = (await client.get(f"/api/v1/promotions/{promo_id}/products", headers=auth(tokens))).json()["items"]
    row = next(i for i in promo if i["product"]["offer_id"] == "ART-A")
    assert (D(row["customer_price"]), row["spp_pct"]) == (D(258), 57)
    xlsx = await client.get(f"/api/v1/promotions/{promo_id}/products/export", headers=auth(tokens))
    assert xlsx.status_code == 200


async def test_calculations_do_not_depend_on_customer_price(client, tokens, sessions):
    p = await seed(sessions, await user_id_of(client, tokens))
    calc = "/api/v1/price/calculate"
    keep = ("margin", "promo_margin", "min_price", "target_price", "unit_profit", "gap", "price")

    async def snapshot():
        calcs = [(await client.post(calc, json={"product_id": str(x.id)}, headers=auth(tokens))).json()["result"]
                 for x in p.values()]
        table = (await client.get("/api/v1/price", headers=auth(tokens))).json()["items"]
        products = (await client.get("/api/v1/products", headers=auth(tokens))).json()["items"]
        strip = lambda rows: [{k: v for k, v in r.items() if k in keep or k.startswith("margin")} for r in rows]
        return calcs, strip(table), strip(products)

    before = await snapshot()
    for x in p.values():
        await add_customer(sessions, x.id, "100")
    assert await snapshot() == before  # маржа, минимальная цена, прибыль — от вашей цены


async def test_product_page_block(client, tokens, sessions):
    p = await seed(sessions, await user_id_of(client, tokens))
    a = p["A"]
    async with sessions() as db:  # ваша цена 600 была и 10 дней назад
        first = (await db.execute(select(ProductPrice).where(ProductPrice.product_id == a.id))).scalar_one()
        first.snapshot_at = datetime.now(UTC) - timedelta(days=10)
        await db.commit()
    await add_customer(sessions, a.id, "300", days_ago=5)
    await add_customer(sessions, a.id, "258", days_ago=0)
    today = today_msk()
    r = await client.get(f"/api/v1/products/{a.id}/stats", headers=auth(tokens),
                         params={"date_from": str(today - timedelta(days=7)), "date_to": str(today)})
    assert r.status_code == 200, r.text
    block = r.json()["customer_price"]
    assert block["known"] and (D(block["now"]["customer_price"]), block["now"]["spp_pct"]) == (D(258), 57)
    days = {d["date"]: d for d in block["days"]}
    assert len(days) == 8
    early = days[str(today - timedelta(days=7))]
    assert early["customer_price"] is None and D(early["price"]) == 600 and early["spp_pct"] is None  # нет данных
    assert (D(days[str(today - timedelta(days=5))]["customer_price"]), days[str(today - timedelta(days=5))]["spp_pct"]) == (D(300), 50)

    other = await client.get(f"/api/v1/products/{p['D'].id}/stats", headers=auth(tokens))
    assert other.json()["customer_price"]["known"] is False
    assert all(d["customer_price"] is None for d in other.json()["customer_price"]["days"])


# ── заявки на скидку ──
@pytest.fixture
def discount_ozon():
    with respx.mock(base_url=settings.OZON_API_URL, assert_all_called=False) as mock:
        yield td.FakeOzon(mock)


async def test_discount_rows(sessions, client, tokens, discount_ozon):
    user_id = await td.ready(sessions, client, tokens)
    pid = await td.product_id(sessions, user_id, 1001)
    await add_customer(sessions, pid, "232.20")
    discount_ozon.tasks = [td.task(1, td.SKU[1001], "500"), td.task(2, td.SKU[1002], "480")]
    await td.sync(sessions, user_id)
    rows = {x["ozon_task_id"]: x for x in (await client.get(td.URL, headers=auth(tokens))).json()["items"]}
    assert (D(rows[1]["customer_price"]), rows[1]["spp_pct"]) == (D("232.20"), 57)
    assert rows[2]["customer_price"] is None
    r = await client.get(td.URL, params={"sort": "customer_price"}, headers=auth(tokens))
    assert r.status_code == 200
    assert (await client.get(f"{td.URL}/export", headers=auth(tokens))).status_code == 200


# ── цены списком: предпросмотр и шаблон ──
async def test_bulk_preview_and_template(client, tokens, sessions, ozon):  # noqa: F811
    env = await tpu.ready(client, tokens, sessions)
    await add_customer(sessions, env["products"][1001], "232.20")
    r = await client.post("/api/v1/prices/bulk/preview", headers=auth(tokens), json={
        "strategy": {"kind": "percent", "value": "10"}, "product_ids": [str(env["products"][1001]), str(env["products"][1002])]})
    assert r.status_code == 200, r.text
    items = {i["product"]["offer_id"]: i for i in r.json()["items"]}
    assert (D(items[tpu.OFFER]["customer_price"]), items[tpu.OFFER]["spp_pct"]) == (D("232.20"), 57)
    assert all(i["customer_price"] is None for k, i in items.items() if k != tpu.OFFER)
    csv_text = (await client.get("/api/v1/prices/bulk/template", params={"format": "csv"}, headers=auth(tokens))).text
    assert "Цена для покупателя, руб. (справочно)" in csv_text and "СПП, % (справочно)" in csv_text

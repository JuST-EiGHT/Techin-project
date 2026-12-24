"""Прибыль по товарам (шаг 3.4): группы начислений, отнесение по отправлению, «Не распределено», API и CSV."""
import csv
import io
from datetime import date, datetime, timezone
from decimal import Decimal

from app.engine.product_pnl import LineIn, ProductRow, compute, group_of, per_unit
from app.models.product import Product
from tests.test_pnl_api import add_api_day, pnl, user_id
from tests.test_report_pnl import MONTH, OWNER, WEEK, auth, import_reference_costs, set_profile, upload

D = date(2026, 9, 8)
WEEK_PARAMS = {"date_from": "2026-09-07", "date_to": "2026-09-13"}


def ln(type_name, amount, offer=None, qty=None, posting=None, day=D):
    return LineIn(day, type_name, Decimal(amount), qty, offer, "", "", posting)


def test_groups_by_type_name():
    assert group_of("Выручка") == "revenue"
    assert group_of("Вознаграждение за продажу") == group_of("Возврат вознаграждения") == "commission"
    for name in ("Логистика", "Доставка до места выдачи", "Упаковка товара партнёрами",
                 "Обеспечение материалами для упаковки товара", "Кросс-докинг", "Дополнительная упаковка на складе Ozon"):
        assert group_of(name) == "logistics", name
    # 4.2a — как юнит-экономика Ozon: возвраты, реклама и хранение — своими группами
    for name in ("Обратная логистика", "Обработка возвратов, отмен и невыкупов партнёрами"):
        assert group_of(name) == "returns", name
    for name in ("Звёздные товары", "Оплата за клик", "Продвижение с оплатой за заказ", "Продвижение товара"):
        assert group_of(name) == "ads", name
    for name in ("Размещение на складе", "Размещение товаров на складах Ozon"):
        assert group_of(name) == "storage", name
    for name in ("Баллы за скидки", "Эквайринг", "Возврат выручки", "Вывоз товара со склада силами Ozon",
                 "Страхование товара от массовых повреждений"):
        assert group_of(name) == "other", name


def test_attribution_cost_and_unallocated():
    lines = [
        ln("Выручка", "1000", "A", 2, "P1"), ln("Вознаграждение за продажу", "-200", "A", 2, "P1"),
        ln("Логистика", "-100", None, None, "P1"),  # без артикула, но отправление с одним товаром → A
        ln("Выручка", "500", "B", 1, "P2"), ln("Выручка", "300", "C", 1, "P2"),
        ln("Эквайринг", "-8", None, None, "P2"),  # в отправлении два товара → не делим
        ln("Размещение на складе", "-50"),  # без товара и отправления
        ln("Выручка", "700", "X", 1),  # нет себестоимости
    ]
    costs = {"A": (Decimal(100), None), "B": (Decimal(200), Decimal(1)), "C": (Decimal(100), None)}
    r = compute(lines, {"P1": {"A"}, "P2": {"B", "C"}}, lambda o, d: costs.get(o), True, Decimal("1.22"))
    rows = {row.offer_id: row for row in r.rows}
    a = rows["A"]
    assert (a.qty, a.revenue, a.commission, a.logistics, a.total, a.by_posting) == (
        2, Decimal(1000), Decimal(-200), Decimal(-100), Decimal(700), Decimal(-100)
    )
    assert a.cost == Decimal("244.00") and a.profit == Decimal("456.00") and a.margin == Decimal("45.60")
    assert a.avg_price == Decimal("500.00")
    assert a.roi == Decimal("186.89")  # 456 / 244: прибыль на рубль себестоимости
    assert rows["B"].cost == Decimal(200)  # у артикула своя ставка: без НДС
    x = rows["X"]
    assert x.cost_missing and (x.cost, x.profit, x.margin, x.roi) == (None, None, None, None)  # не 0 (правило 5)
    assert r.unallocated.total == Decimal(-58) and r.unallocated.multi_product == Decimal(-8)
    assert r.period_total == sum((row.total for row in r.rows), Decimal(0)) + r.unallocated.total
    # плательщик НДС с вычетом — себестоимость без НДС
    r = compute(lines, {}, lambda o, d: costs.get(o), False, Decimal("1.22"))
    assert {row.offer_id: row.cost for row in r.rows}["A"] == Decimal(200)


async def by_product(client, tokens, **params):
    r = await client.get("/api/v1/pnl/by-product", params={**WEEK_PARAMS, **params}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    return r.json()


async def test_reference_week_by_product(client, tokens):
    await import_reference_costs(client, tokens)
    await set_profile(client, tokens, OWNER)
    await upload(client, tokens, WEEK)
    body = await by_product(client, tokens, limit=500)
    t, un = body["totals"], body["unallocated"]
    assert body["data_source"] == "xlsx" and body["cost_basis"] == "with_vat"
    # всё начисленное — по товарам или в «Не распределено»: сходится с P&L периода (BUSINESS_LOGIC §3)
    assert body["period_total"] == "10955.83"
    assert Decimal(t["total"]) + Decimal(un["total"]) == Decimal("10955.83")
    assert (t["revenue"], t["cost"], t["qty"], t["missing_cost"]) == ("23712.03", "12374.90", 39, 0)
    assert Decimal(t["profit"]) + Decimal(un["total"]) == Decimal("-1419.07")
    assert sum(1 for i in body["items"] if i["qty"]) == 16  # позиций с выручкой
    assert un["by_type"] == {
        "Страхование товара от массовых повреждений": "-2108.90",
        "Продвижение с оплатой за заказ": "-1728.51",  # номер кампании, а не отправления — товар неизвестен
        "Размещение на складе": "-1573.77",
    }
    top = body["items"][0]
    assert (top["offer_id"], top["qty"], top["revenue"], top["avg_price"]) == ("6004-2RS.CM.SRL.NAC.TH", 19, "10487.05",
                                                                               "551.95")
    assert (top["commission"], top["logistics"], top["cost"], top["profit"], top["margin"]) == (
        "-9162.18", "-1657.69", "5215.50", "3166.22", "30.19"
    )
    assert top["by_type"]["Выручка"] == "10487.05"
    returned = next(i for i in body["items"] if i["offer_id"] == "ACB355222.NAC.JP")
    assert (returned["qty"], returned["returned_qty"]) == (1, 1)
    # тот же отчёт по report_id — те же цифры
    report_id = (await client.get("/api/v1/reports", headers=auth(tokens))).json()["items"][0]["id"]
    same = await by_product(client, tokens, report_id=report_id, limit=500, date_from="2026-01-01", date_to="2026-01-31")
    assert same["totals"] == t and same["report_id"] == report_id


async def test_sort_search_and_pages(client, tokens):
    await import_reference_costs(client, tokens)
    await upload(client, tokens, WEEK)
    by_margin = (await by_product(client, tokens, sort="margin", order="desc", limit=500))["items"]
    margins = [Decimal(i["margin"]) for i in by_margin if i["margin"] is not None]
    assert margins == sorted(margins, reverse=True) and by_margin[-1]["margin"] is None  # пустые — в конце
    by_qty = (await by_product(client, tokens, sort="qty", order="asc"))["items"]
    assert [i["qty"] for i in by_qty] == sorted(i["qty"] for i in by_qty)
    found = await by_product(client, tokens, search="acb")
    assert found["total"] == 2 and {i["offer_id"] for i in found["items"]} == {"ACB355222.NAC.JP", "ACB325520.NAC.JP"}
    assert found["totals"]["products"] == 22  # итоги — по всем товарам периода
    page = await by_product(client, tokens, limit=5, offset=20)
    assert (page["total"], len(page["items"]), page["offset"]) == (22, 2, 20)
    r = await client.get("/api/v1/pnl/by-product", params={"sort": "price"}, headers=auth(tokens))
    assert (r.status_code, r.json()["detail"]) == (400, "Сортировка: недопустимое значение")


async def test_search_by_sku_barcode_and_found_totals(client, tokens, sessions):
    """Правка 16.11: поиск — и по SKU, и по штрихкоду (как общий фильтр товара); найдено меньше, чем всё, — found:
    итоги по найденным строкам (карточки и «Итого»), totals — по всем товарам периода, как были."""
    await import_reference_costs(client, tokens)
    await upload(client, tokens, WEEK)
    everything = await by_product(client, tokens, limit=500)
    assert everything["found"] is None  # без поиска и фильтров итог один — totals
    acb = next(i for i in everything["items"] if i["offer_id"] == "ACB355222.NAC.JP")
    assert acb["sku"]
    by_sku = await by_product(client, tokens, search=acb["sku"])
    assert [i["offer_id"] for i in by_sku["items"]] == ["ACB355222.NAC.JP"]
    f = by_sku["found"]
    assert (f["products"], f["qty"], f["revenue"], f["profit"], f["margin"]) == (
        1, acb["qty"], acb["revenue"], acb["profit"], acb["margin"])
    assert by_sku["totals"] == everything["totals"]  # итоги периода не меняются

    uid = await user_id(client, tokens)  # SKU и штрихкод — и из каталога: в начислениях Ozon API SKU бывает пустым
    async with sessions() as db:
        db.add(Product(user_id=uid, ozon_product_id=1, ozon_sku=999000111, offer_id=acb["offer_id"], name=acb["name"],
                       barcode="4607001234567", synced_at=datetime.now(timezone.utc)))
        await db.commit()
    for code in ("4607001234567", "999000111"):
        assert [i["offer_id"] for i in (await by_product(client, tokens, search=code))["items"]] == [acb["offer_id"]]

    acbs = await by_product(client, tokens, search="acb", limit=500)  # итог по найденным = сумма их строк
    for key in ("revenue", "commission", "logistics", "total", "cost", "profit"):
        assert Decimal(acbs["found"][key]) == sum(Decimal(i[key]) for i in acbs["items"]), key
    none = await by_product(client, tokens, search="нет-такого")
    assert none["total"] == 0 and none["found"]["products"] == 0 and none["found"]["revenue"] == "0.00"
    assert none["found"]["margin"] is None  # не 0 %: считать не из чего
    loss = await by_product(client, tokens, filter="loss", limit=500)  # быстрый фильтр — тоже по найденным
    assert loss["found"]["products"] == loss["total"] and Decimal(loss["found"]["profit"]) < 0


async def test_sort_by_any_column(client, tokens):
    """Сортировка по любой колонке таблицы (правка 16.11.2026): суммы, артикул, «на 1 шт.»; пустые — в конце."""
    await import_reference_costs(client, tokens)
    await upload(client, tokens, WEEK)
    by_commission = (await by_product(client, tokens, sort="commission", order="asc", limit=500))["items"]
    values = [Decimal(i["commission"]) for i in by_commission]
    assert values == sorted(values)
    by_offer = (await by_product(client, tokens, sort="offer_id", order="desc", limit=500))["items"]
    offers = [i["offer_id"].lower() for i in by_offer]
    assert offers == sorted(offers, reverse=True)
    by_unit = (await by_product(client, tokens, sort="unit_cost", order="desc", limit=500))["items"]
    unit_cost = [(i["per_unit"] or {}).get("cost") for i in by_unit]
    known = [Decimal(c) for c in unit_cost if c is not None]
    assert known == sorted(known, reverse=True) and unit_cost[-1] is None
    assert None not in unit_cost[: len(known)]  # без себестоимости (и без продаж) — в конце


async def test_vat_deduction_cost_without_vat_and_missing_cost(client, tokens):
    await set_profile(client, tokens, {"legal_form": "ooo", "regime": "osn", "vat_mode": "general",
                                       "vat_rate_pct": "22", "effective_from": "2026-01-01"})
    await client.put("/api/v1/costs/6004-2RS.CM.SRL.NAC.TH", json={"cost_price": "274.50"}, headers=auth(tokens))
    await upload(client, tokens, WEEK)
    body = await by_product(client, tokens, limit=500)
    assert body["cost_basis"] == "without_vat"  # НДС поставщика — к вычету
    items = {i["offer_id"]: i for i in body["items"]}
    assert items["6004-2RS.CM.SRL.NAC.TH"]["cost"] == "5215.50"  # 274,50 × 19 без НДС
    other = items["6306-2Z.C3.SRL.NAC.JP"]
    assert other["cost_missing"] and other["profit"] is None and other["margin"] is None
    assert body["totals"]["missing_cost"] == 15
    assert any(w.startswith("Не найдена себестоимость у 15 товаров") for w in body["warnings"])


async def test_api_lines_by_product(client, tokens, sessions):
    await client.put("/api/v1/costs/A-1", json={"cost_price": "100", "vat_multiplier": "1"}, headers=auth(tokens))
    uid = await user_id(client, tokens)
    await add_api_day(sessions, uid, date(2026, 9, 14), [
        ("Выручка", "1000", 2, "A-1"), ("Вознаграждение за продажу", "-150", None, "A-1"),
        ("Логистика", "-60", None, "A-1"), ("Подписка Premium", "-50", None, None),
    ])
    body = await by_product(client, tokens, date_from="2026-09-14", date_to="2026-09-14")
    item = body["items"][0]
    assert body["data_source"] == "api" and any(w.startswith("По данным Ozon API") for w in body["warnings"])
    assert (item["offer_id"], item["qty"], item["commission"], item["logistics"], item["cost"], item["profit"]) == (
        "A-1", 2, "-150.00", "-60.00", "200.00", "590.00"
    )
    assert body["unallocated"]["by_type"] == {"Подписка Premium": "-50.00"}


async def test_realization_report_and_isolation(client, tokens):
    month = await upload(client, tokens, MONTH)
    r = await client.get("/api/v1/pnl/by-product", params={"report_id": month["id"]}, headers=auth(tokens))
    assert r.status_code == 400 and r.json()["detail"].startswith("В отчёте о реализации нет удержаний Ozon по товарам")
    await client.post("/api/v1/auth/register", json={"email": "other@example.com", "password": "strongpass1"})
    login = {"email": "other@example.com", "password": "strongpass1"}
    other = (await client.post("/api/v1/auth/login", json=login)).json()
    r = await client.get("/api/v1/pnl/by-product", params={"report_id": month["id"]}, headers=auth(other))
    assert r.status_code == 404
    empty = await by_product(client, other)
    assert empty["items"] == [] and empty["data_source"] == "none" and empty["period_total"] == "0.00"


async def test_csv_export(client, tokens):
    await import_reference_costs(client, tokens)
    await client.patch("/api/v1/settings", json={"supplier_payment": "after_sale"}, headers=auth(tokens))
    await upload(client, tokens, WEEK)
    r = await client.get("/api/v1/pnl/by-product/export", params={**WEEK_PARAMS, "sort": "profit"},
                         headers=auth(tokens))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "filename*=UTF-8''%D0%9F%D1%80%D0%B8%D0%B1%D1%8B%D0%BB%D1%8C" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")  # BOM — Excel откроет кириллицу
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    assert rows[0][0] == "Артикул" and rows[0][13] == "Долг поставщику, руб."  # подпись — по настройке
    assert rows[0][8:11] == ["Возвраты и невыкупы, руб.", "Реклама, руб.", "Хранение, руб."]  # 4.2a
    assert rows[1][0] == "6004-2RS.CM.SRL.NAC.TH" and rows[1][14] == "3166,22" and rows[1][15] == "30,19"
    assert rows[-2][1].startswith("Не распределено") and rows[-2][12] == "-5411,18"
    assert rows[-1][1] == "Итого за период" and rows[-1][12] == "10955,83" and len(rows) == 22 + 3


async def test_cache_reset_after_cost_change(client, tokens):
    await upload(client, tokens, WEEK)
    before = await by_product(client, tokens, search="6004-2RS.CM")
    assert before["items"][0]["cost_missing"]
    await client.put("/api/v1/costs/6004-2RS.CM.SRL.NAC.TH", json={"cost_price": "225"}, headers=auth(tokens))
    after = await by_product(client, tokens, search="6004-2RS.CM")
    assert after["items"][0]["cost"] == "5215.50"  # 225 × 19 × 1,22
    assert (await pnl(client, tokens))["pnl"]["owed"] == "5215.50"  # и P&L периода тот же


def test_per_unit_economics():
    row = ProductRow("A", qty=4, revenue=Decimal(1000), commission=Decimal(-200), logistics=Decimal(-90),
                     other=Decimal(10), total=Decimal(720), cost=Decimal(400))
    u = per_unit(row)
    assert (u["price"], u["commission"], u["logistics"], u["other"], u["total"], u["cost"], u["profit"]) == (
        Decimal("250.00"), Decimal("-50.00"), Decimal("-22.50"), Decimal("2.50"), Decimal("180.00"), Decimal("100.00"),
        Decimal("80.00"),
    )
    assert (u["commission_pct"], u["cost_pct"], u["profit_pct"]) == (Decimal("-20.00"), Decimal("40.00"), Decimal("32.00"))
    assert per_unit(ProductRow("B", qty=0, other=Decimal(-30), total=Decimal(-30))) is None  # штук нет — не 0
    no_cost = per_unit(ProductRow("C", qty=2, revenue=Decimal(100), total=Decimal(80), cost_missing=True))
    assert (no_cost["cost"], no_cost["profit"], no_cost["profit_pct"]) == (None, None, None)


async def test_reference_week_unit_economics_and_period_by_type(client, tokens):
    await import_reference_costs(client, tokens)
    await upload(client, tokens, WEEK)
    body = await by_product(client, tokens, limit=500)
    top = body["items"][0]
    assert top["offer_id"] == "6004-2RS.CM.SRL.NAC.TH" and top["qty"] == 19
    u = top["per_unit"]  # итог товара / 19 шт.
    assert (u["price"], u["commission"], u["logistics"], u["total"], u["cost"], u["profit"]) == (
        "551.95", "-482.22", "-87.25", "441.14", "274.50", "166.64"
    )
    assert (u["commission_pct"], u["logistics_pct"], u["cost_pct"], u["profit_pct"]) == ("-87.37", "-15.81", "49.73", "30.19")
    assert u["profit_pct"] == top["margin"]
    assert all(i["per_unit"] is None for i in body["items"] if i["qty"] == 0)
    # на что ушли деньги: все начисления периода по статьям, самые большие удержания — первыми
    by_type = body["period_by_type"]
    assert sum(Decimal(v) for v in by_type.values()) == Decimal("10955.83")  # = все начисления периода
    assert by_type["Выручка"] == "23712.03"
    values = [Decimal(v) for v in by_type.values()]
    assert values == sorted(values)


async def test_report_units_match_by_product(client, tokens):
    """«Продажи по товарам» отчёта: прибыль на 1 шт., маржа и рентабельность — те же, что в «Прибыли по товарам» отчёта."""
    async def units(report_id):
        return await client.get(f"/api/v1/reports/{report_id}/units", headers=auth(tokens))

    await import_reference_costs(client, tokens)
    await set_profile(client, tokens, OWNER)
    week = await upload(client, tokens, WEEK)
    body = (await units(week["id"])).json()
    assert body["cost_basis"] == "with_vat"
    # 19 шт.: прибыль 3 166,22, выручка 10 487,05, себестоимость с НДС 5 215,50
    assert body["items"]["6004-2RS.CM.SRL.NAC.TH"] == {"profit": "166.64", "margin": "30.19", "roi": "60.71"}
    assert set(body["items"]) == set(week["summary"]["by_article"])  # ровно проданные товары, все
    rows = {i["offer_id"]: i for i in (await by_product(client, tokens, report_id=week["id"], limit=500))["items"]}
    for offer, u in body["items"].items():
        assert (u["profit"], u["margin"], u["roi"]) == (rows[offer]["per_unit"]["profit"], rows[offer]["margin"], rows[offer]["roi"])
    month = await upload(client, tokens, MONTH)  # реализация: удержаний Ozon по товарам нет — не 0, а отказ
    r = await units(month["id"])
    assert r.status_code == 400 and "нет удержаний Ozon по товарам" in r.json()["detail"]


async def test_report_units_without_cost_are_null(client, tokens):
    week = await upload(client, tokens, WEEK)  # справочник себестоимости пуст
    items = (await client.get(f"/api/v1/reports/{week['id']}/units", headers=auth(tokens))).json()["items"]
    assert items and all(u == {"profit": None, "margin": None, "roi": None} for u in items.values())


async def test_report_units_use_report_vat(client, tokens):
    """Поправка «НДС поставщика» этого отчёта действует и на товары — у которых нет своей ставки, как в P&L отчёта."""
    offer = "6004-2RS.CM.SRL.NAC.TH"
    csv_file = f"offer_id,cost_price\n{offer},225\n".encode()
    r = await client.post("/api/v1/costs/import", params={"dry_run": False}, headers=auth(tokens),
                          files={"file": ("costs.csv", csv_file, "text/csv")})
    assert r.json()["counts"]["new"] == 1
    week = await upload(client, tokens, WEEK)

    async def roi():
        return (await client.get(f"/api/v1/reports/{week['id']}/units", headers=auth(tokens))).json()["items"][offer]["roi"]

    assert await roi() == "60.71"  # 22 %: 3 166,22 / 5 215,50
    await client.patch(f"/api/v1/reports/{week['id']}", json={"vat_multiplier": "1"}, headers=auth(tokens))
    assert await roi() == "96.06"  # без НДС: (8 381,72 − 4 275,00) / 4 275,00

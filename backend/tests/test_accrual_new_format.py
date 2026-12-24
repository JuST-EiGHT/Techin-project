"""Новый формат отчёта Ozon по начислениям (решение владельца 03.12.2026): продажа — «Сумма реализации», а не «Выручка».
Тот же отчёт в новом формате даёт те же цифры везде — разбор, P&L, P&L строками, прибыль по товарам, продажи по дням;
старые отчёты с «Выручкой» — как раньше (`engine/accrual_types`)."""
import io
from decimal import Decimal

import openpyxl

from app.engine import accrual_types as at
from app.engine import product_pnl, profit_structure
from app.engine.tax import split_accruals
from app.integrations.xlsx import parse_report
from tests.conftest import reference_costs
from tests.test_report_pnl import FIXTURES, OWNER, WEEK, XLSX_TYPE, auth, import_reference_costs, set_profile

D = Decimal
WEEK_FROM, WEEK_TO = "2026-09-07", "2026-09-13"
RENAMED = {"Выручка": "Сумма реализации", "Возврат выручки": "Возврат суммы реализации"}


def new_format(name: str = WEEK) -> bytes:
    """Эталонная неделя, как её выгружает Ozon с ноября 2026: «Выручка» → «Сумма реализации»."""
    wb = openpyxl.load_workbook(FIXTURES / name)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.strip() in RENAMED:
                    c.value = RENAMED[c.value.strip()]
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_sale_kind():
    assert at.sale_kind("Выручка") == at.sale_kind("Сумма  реализации") == at.REVENUE
    assert at.sale_kind("Возврат выручки") == at.sale_kind("Возврат суммы реализации") == at.RETURN
    assert at.sale_kind("Баллы за скидки") is None and at.sale_kind(None) is None
    assert product_pnl.group_of("Сумма реализации") == "revenue" and product_pnl.is_sales("Сумма реализации")
    assert product_pnl.group_of("Возврат суммы реализации") == "other"  # сторона продаж, не расход на возврат
    assert profit_structure.group_of("Возврат суммы реализации") == profit_structure.RETURNS
    # возврат продажи уменьшает доход, а не идёт в удержания Ozon
    assert split_accruals({"Сумма реализации": D(1000), "Возврат суммы реализации": D(-200), "Логистика": D(-50)}) == (
        D(800), D(50))


def test_parse_new_format_equals_old():
    costs = reference_costs()
    old, new = parse_report((FIXTURES / WEEK).read_bytes(), costs), parse_report(new_format(), costs)
    assert new.by_type["Сумма реализации"] == old.by_type["Выручка"] == D("23712.03")
    assert (new.revenue_base, new.cost_sales, new.auto_total) == (old.revenue_base, old.cost_sales, old.auto_total)
    assert new.by_article == old.by_article and len(new.by_article) == 16
    assert new.warnings == old.warnings == []


async def _figures(client, tokens) -> dict:
    week = {"date_from": WEEK_FROM, "date_to": WEEK_TO}
    pnl = (await client.get("/api/v1/pnl", params=week, headers=auth(tokens))).json()
    products = (await client.get("/api/v1/pnl/by-product", params=week, headers=auth(tokens))).json()
    # продажи по начислениям — по каждому товару по дням (`sales_daily`): «Аналитика продаж» с 10.8a — по заказам
    sales = []
    for offer in sorted(r["offer_id"] for r in products["items"]):
        r = await client.get("/api/v1/sales/daily", params={**week, "offer_id": offer}, headers=auth(tokens))
        assert r.status_code == 200, r.text
        if any(d["qty_sold"] or d["qty_returned"] for d in r.json()["days"]):
            sales.append((offer, [(d["date"], d["qty_sold"], d["qty_returned"], d["revenue"]) for d in r.json()["days"]]))
    return {
        "pnl": {k: pnl["pnl"][k] for k in ("effective_total", "owed", "profit_before_tax", "tax", "net", "margin")},
        "revenue": pnl["revenue_base"], "cost_sales": pnl["cost_sales"],
        "statement": [(r["key"], r["amount"]) for r in pnl["statement"]["rows"]],
        "products": sorted((r["offer_id"], r["qty"], r["revenue"], r["profit"]) for r in products["items"]),
        "sales": sales,
    }


async def test_new_format_report_counts_like_old(client, tokens):
    await import_reference_costs(client, tokens)
    await set_profile(client, tokens, OWNER)

    async def upload(content: bytes) -> dict:
        r = await client.post("/api/v1/reports/upload", headers=auth(tokens), files={"file": (WEEK, content, XLSX_TYPE)})
        assert r.status_code == 201, r.text
        return r.json()

    old_report = await upload((FIXTURES / WEEK).read_bytes())
    old = await _figures(client, tokens)
    assert old["revenue"] == "23712.03" and old["pnl"]["profit_before_tax"] == "-1419.07"  # эталон BUSINESS_LOGIC §3
    assert len(old["products"]) >= 16 and len(old["sales"]) >= 16  # продажи и товары есть — сравнение не пустое
    assert (await client.delete(f"/api/v1/reports/{old_report['id']}", headers=auth(tokens))).status_code in (200, 204)

    new_report = await upload(new_format())
    assert new_report["revenue_base"] == "23712.03" and new_report["cost_sales"] == "10143.36"
    assert await _figures(client, tokens) == old

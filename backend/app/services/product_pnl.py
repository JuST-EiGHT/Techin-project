"""Прибыль по товарам за период или по отчёту (шаг 3.4). Расчёт — engine/product_pnl.

Данные — те же строки начислений по дням, что у P&L периода (services/pnl_data): источник за каждый день
auto / xlsx / api, пропуски видны. Себестоимость с НДС поставщика или без — по налоговому профилю на
начало периода. Результат периода кэшируется (pnl_cache, сброс — как у P&L); сортировка, поиск и
страницы — по нему, без пересчёта.
"""
import csv
import io
import uuid
from dataclasses import dataclass, replace
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import product_pnl as engine
from app.integrations.xlsx.common import norm
from app.models.accrual import SOURCE_XLSX
from app.models.product import Product
from app.models.report import Report
from app.services import pnl_data, storage_report
from app.services.costs import load_cost_history
from app.services.pnl_cache import cache
from app.services.pnl_service import PnLRequest, PnLRequestError, coverage_out, coverage_warnings
from app.services.tax_profile import default_supplier_vat_pct, load_profiles, profile_on

# сортировка таблицы «Прибыль по товарам» — по любой колонке (правка владельца 16.11.2026): суммы за период, артикул
# и название, «на 1 шт.» (unit_*: из per_unit — юнит-экономика)
MONEY_SORTS = ("revenue", "profit", "margin", "total", "avg_price", "commission", "logistics", "returns", "ads",
               "storage", "other", "cost")
ZERO_WHEN_EMPTY = ("returns", "ads", "storage")  # в таблице пустое показывается нулём — и сортируется так же
COUNT_SORTS = ("qty", "returned_qty")
TEXT_SORTS = ("offer_id", "name")
UNIT_SORTS = tuple(f"unit_{f}" for f in ("price", *engine.UNIT_FIELDS))
SORTS = (*MONEY_SORTS, *COUNT_SORTS, *TEXT_SORTS, *UNIT_SORTS)
WITHOUT_VAT = "without_vat"
WITH_VAT = "with_vat"


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(Decimal(v).quantize(engine.CENT))


@dataclass
class Runner:
    """Движок прибыли по товарам с себестоимостью и НДС периода: run(строки) — для всего периода или его части
    (аналитика по дням, шаг 10.3, — тот же расчёт, что и «Прибыль по товарам»)."""

    posting_offers: dict[str, set[str]]
    cost_of: engine.CostLookup
    with_vat: bool
    default_vat: Decimal
    storage_shares: engine.StorageShares | None = None  # доли хранения по отчёту Ozon о размещении (4.2a)
    order_prices: engine.OrderPrices | None = None  # полная цена продавца из заказов — для долей рекламы (24.12.2026)

    def __call__(self, lines: list[pnl_data.Line]) -> engine.ProductPnL:
        return engine.compute(
            [engine.LineIn(ln.day, ln.type_name, ln.amount, ln.quantity, ln.offer_id, ln.sku, ln.name, ln.posting_number)
             for ln in lines],
            self.posting_offers, self.cost_of, self.with_vat, self.default_vat, self.storage_shares,
            self.order_prices,
        )


async def runner(db: AsyncSession, user_id: uuid.UUID, req: PnLRequest, lines: list[pnl_data.Line]) -> Runner:
    history = await load_cost_history(db, user_id)
    row = profile_on(await load_profiles(db, user_id), req.date_from)
    with_vat = not (row is not None and row.vat_mode == "general")  # НДС с вычетом — поставщику без НДС
    if req.vat_multiplier is not None:
        default_vat = req.vat_multiplier
    else:
        default_vat = 1 + (Decimal(row.supplier_vat_pct) if row else default_supplier_vat_pct(req.date_from)) / 100

    def cost_of(offer: str, day):
        rec = history.record_at(offer, day)
        if rec is None:
            return None
        return Decimal(rec.cost_price), Decimal(rec.vat_multiplier) if rec.vat_multiplier is not None else None

    numbers = {ln.posting_number for ln in lines if not ln.offer_id and ln.posting_number}
    days = [ln.day for ln in lines] or [req.date_from]
    shares = await storage_report.shares(db, user_id, min(days), max(days))
    return Runner(await pnl_data.posting_offers(db, user_id, numbers), cost_of, with_vat, default_vat, shares)


async def compute(db: AsyncSession, user_id: uuid.UUID, req: PnLRequest, report: Report | None = None) -> dict:
    """Все товары периода (или отчёта по начислениям), «Не распределено», итоги, источник и предупреждения."""
    if report is not None:
        if report.report_type != "accrual":
            raise PnLRequestError(
                "В отчёте о реализации нет удержаний Ozon по товарам — прибыль по товарам считается по отчётам по "
                "начислениям и данным Ozon API. Продажи и себестоимость по товарам — на странице отчёта."
            )
        req = replace(req, date_from=report.period_start, date_to=report.period_end, source=SOURCE_XLSX)
    req.check()
    params = {**req.params(), "report_id": str(report.id) if report else None}
    if (hit := await cache.get(user_id, "by-product", params)) is not None:
        return hit

    cov = (
        pnl_data.report_coverage(report) if report is not None
        else await pnl_data.coverage(db, user_id, req.date_from, req.date_to, req.source)
    )
    lines = await pnl_data.load_lines(db, user_id, cov)
    run = await runner(db, user_id, req, lines)
    run.order_prices = await pnl_data.order_prices(db, user_id, lines)
    with_vat, default_vat = run.with_vat, run.default_vat
    result = run(lines)
    await _fill_names(db, user_id, result.rows)

    warnings = coverage_warnings(cov)
    missing = [r for r in result.rows if r.cost_missing]
    if missing:
        warnings.append(
            f"Не найдена себестоимость у {len(missing)} товаров — прибыль и маржа по ним не считаются. "
            "Добавьте себестоимость в справочник."
        )
    if result.revenue_lines_without_article:
        warnings.append(
            f"Строк «Выручка» без артикула: {result.revenue_lines_without_article} — они в «Не распределено»."
        )
    if result.unallocated.multi_product:
        warnings.append(
            f"Начисления по отправлениям с несколькими товарами без указания товара — {_s(result.unallocated.multi_product)} ₽ "
            "— в «Не распределено»: делить их между товарами было бы догадкой."
        )
    if any(r.manual_total is not None for r in cov.reports):
        warnings.append("Суммы — по начислениям Ozon, без ручных правок «сколько пришло» из отчётов.")
    storage = _storage_note(result)

    with_cost = [r for r in result.rows if r.profit is not None]
    profit = sum((r.profit for r in with_cost), Decimal(0))
    revenue_with_cost = sum((r.revenue for r in with_cost), Decimal(0))
    totals = {
        "products": len(result.rows),
        "qty": sum(r.qty for r in result.rows),
        "revenue": _s(sum((r.revenue for r in result.rows), Decimal(0))),
        "commission": _s(sum((r.commission for r in result.rows), Decimal(0))),
        "logistics": _s(sum((r.logistics for r in result.rows), Decimal(0))),
        "returns": _s(sum((r.returns for r in result.rows), Decimal(0))),
        "ads": _s(sum((r.ads for r in result.rows), Decimal(0))),
        "storage": _s(sum((r.storage for r in result.rows), Decimal(0))),
        "other": _s(sum((r.other for r in result.rows), Decimal(0))),
        "removal": _s(sum((r.removal for r in result.rows), Decimal(0))),
        "removal_logistics": _s(sum((r.removal_logistics for r in result.rows), Decimal(0))),
        "total": _s(sum((r.total for r in result.rows), Decimal(0))),
        "sales": _s(sum((r.sales for r in result.rows), Decimal(0))),
        "full_sales": _s(sum((r.full_sales for r in result.rows), Decimal(0))),
        "new_qty": sum(r.new_qty for r in result.rows),
        "new_income": _s(sum((r.new_income for r in result.rows), Decimal(0))),
        "new_full": _s(sum((r.new_full for r in result.rows), Decimal(0))),
        "not_bought": sum(r.not_bought for r in result.rows),
        "returned_qty": sum(r.returned_qty for r in result.rows),
        "cost": _s(sum((r.cost for r in with_cost), Decimal(0))),
        "profit": _s(profit),
        "margin": _s(profit / revenue_with_cost * 100) if revenue_with_cost > 0 else None,
        "missing_cost": len(missing),
    }
    value = {
        "date_from": req.date_from.isoformat(),
        "date_to": req.date_to.isoformat(),
        "source": req.source,
        "report_id": str(report.id) if report else None,
        "data_source": cov.data_source,
        "coverage": coverage_out(cov),
        "cost_basis": WITH_VAT if with_vat else WITHOUT_VAT,
        "supplier_vat": str(default_vat.quantize(Decimal("0.001"))),
        "items": [_row(r) for r in result.rows],
        "totals": totals,
        "unallocated": {
            "total": _s(result.unallocated.total),
            "lines": result.unallocated.lines,
            "multi_product": _s(result.unallocated.multi_product),
            "by_type": {k: _s(v) for k, v in sorted(result.unallocated.by_type.items(), key=lambda kv: kv[1])},
            "by_group": {k: _s(v) for k, v in result.unallocated.by_group.items()},
        },
        "storage": storage,
        "period_total": _s(result.period_total),
        # «на что ушли деньги»: все начисления периода по статьям — сначала самые большие удержания
        "period_by_type": {k: _s(v) for k, v in sorted(_by_type(lines).items(), key=lambda kv: kv[1])},
        "warnings": warnings,
    }
    await cache.set(user_id, "by-product", params, value)
    return value


def _by_type(lines) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for ln in lines:
        out[ln.type_name] = out.get(ln.type_name, Decimal(0)) + ln.amount
    return out


async def _fill_names(db: AsyncSession, user_id: uuid.UUID, rows: list[engine.ProductRow]) -> None:
    """Товар попал в таблицу только хранением по отчёту о размещении (продаж нет) — название и SKU из каталога."""
    empty = {r.offer_id: r for r in rows if not r.name}
    if not empty:
        return
    for offer, name, sku in (await db.execute(
        select(Product.offer_id, Product.name, Product.ozon_sku)
        .where(Product.user_id == user_id, Product.offer_id.in_(empty))
    )).all():
        empty[offer].name = name or ""
        empty[offer].sku = empty[offer].sku or (str(sku) if sku else "")


def _storage_note(result: engine.ProductPnL) -> dict:
    """Хранение: сколько поделено по отчёту Ozon о размещении, сколько осталось без товара (отчёта за эти дни нет)."""
    by_report = sum((r.storage_by_report for r in result.rows), Decimal(0))
    left = result.unallocated.by_group.get("storage", Decimal(0))
    return {"by_report": _s(by_report), "unallocated": _s(left), "has_report": by_report != 0}


def _row(r: engine.ProductRow) -> dict:
    return {
        "offer_id": r.offer_id, "name": r.name, "sku": r.sku, "qty": r.qty, "returned_qty": r.returned_qty,
        "not_bought": r.not_bought, "buyout_pct": str(r.buyout_pct) if r.buyout_pct is not None else None,
        "revenue": _s(r.revenue), "sales": _s(r.sales), "full_sales": _s(r.full_sales),
        "new_qty": r.new_qty, "new_income": _s(r.new_income), "new_full": _s(r.new_full),
        "avg_price": _s(r.avg_price), "commission": _s(r.commission),
        "logistics": _s(r.logistics), "returns": _s(r.returns), "ads": _s(r.ads), "storage": _s(r.storage),
        "storage_by_report": _s(r.storage_by_report),
        "other": _s(r.other), "removal": _s(r.removal), "removal_logistics": _s(r.removal_logistics),
        "total": _s(r.total), "by_posting": _s(r.by_posting),
        "cost": _s(r.cost), "unit_cost": _s(r.unit_cost), "cost_missing": r.cost_missing,
        "profit": _s(r.profit), "margin": _s(r.margin), "roi": _s(r.roi),
        "by_type": {k: _s(v) for k, v in sorted(r.by_type.items(), key=lambda kv: -abs(kv[1]))},
        "per_unit": engine.per_unit(r),
    }


async def report_units(db: AsyncSession, user_id: uuid.UUID, report: Report) -> dict:
    """Прибыль на 1 шт., маржа и рентабельность проданных товаров отчёта — для «Продаж по товарам» на его странице. Расчёт —
    «Прибыль по товарам» этого отчёта, с его поправкой НДС поставщика. Себестоимости нет — null, а не 0."""
    if report.period_start is None or report.period_end is None:
        raise PnLRequestError("У отчёта не определён период — прибыль по товарам не посчитать.")
    vat = Decimal(report.vat_multiplier) if report.vat_multiplier is not None else None
    value = await compute(db, user_id, PnLRequest(report.period_start, report.period_end, vat_multiplier=vat), report)
    return {
        "cost_basis": value["cost_basis"],
        "items": {i["offer_id"]: {"profit": i["per_unit"]["profit"], "margin": i["margin"], "roi": i.get("roi")}
                  for i in value["items"] if i["per_unit"]},
    }


def matches(item: dict, q: str, codes: tuple[str, ...] = ()) -> bool:
    """Строка подходит под поиск (q — уже `norm`): артикул, название, SKU Ozon или штрихкод — как общий фильтр товара.
    codes — SKU и штрихкод товара из каталога: в начислениях Ozon API SKU бывает пустым."""
    return any(q in norm(v) for v in (item["offer_id"], item["name"] or "", item.get("sku") or "", *codes))


def select_rows(items: list[dict], search: str | None, sort: str, order: str,
                catalog: dict[str, tuple[str, ...]] | None = None) -> list[dict]:
    """Поиск по артикулу, названию, SKU и штрихкоду (catalog — артикул → SKU и штрихкод из каталога), сортировка;
    пустые значения (нет себестоимости) — всегда в конце."""
    if search:
        q, codes = norm(search), catalog or {}
        items = [i for i in items if matches(i, q, codes.get(i["offer_id"], ()))]
    present = [i for i in items if sort_value(i, sort) is not None]
    empty = [i for i in items if sort_value(i, sort) is None]
    present.sort(key=lambda i: (sort_value(i, sort), norm(i["offer_id"])), reverse=order == "desc")
    return present + sorted(empty, key=lambda i: norm(i["offer_id"]))


def sort_value(item: dict, sort: str) -> Decimal | int | str | None:
    """Значение колонки для сортировки; нет данных (нет себестоимости, нет продаж для «на 1 шт.») — None."""
    if sort in COUNT_SORTS:
        return item[sort]
    if sort in TEXT_SORTS:
        return norm(item[sort] or "") or None
    if sort in UNIT_SORTS:
        unit = item.get("per_unit") or {}
        value = unit.get(sort.removeprefix("unit_"))
    else:
        value = item[sort]
        if value is None and sort in ZERO_WHEN_EMPTY:
            value = 0
    return None if value is None else Decimal(value)


# быстрые фильтры «Аналитики прибыльности» (10.9): прибыль < 0, маржа ниже порога «низкой маржи» (7.1), нет себестоимости
LOSS, LOW_MARGIN, NO_COST = "loss", "low_margin", "no_cost"
FILTERS = (LOSS, LOW_MARGIN, NO_COST)


def passes(item: dict, kind: str, low_margin: Decimal) -> bool:
    if kind == LOSS:
        return item["profit"] is not None and Decimal(item["profit"]) < 0
    if kind == LOW_MARGIN:  # и в минусе тоже — маржа ниже порога
        return item["margin"] is not None and Decimal(item["margin"]) < low_margin
    return bool(item["cost_missing"])


def totals_of(items: list[dict]) -> dict:
    """Итоги по выбранным строкам (поиск, быстрые фильтры, товары или категория) — «Итого по найденным». Суммы — из строк
    (каждая уже до копейки); прибыль, себестоимость и маржа — только по товарам с себестоимостью, как у итогов периода."""
    def total(key: str) -> str:
        return _s(sum((Decimal(i[key] or 0) for i in items), Decimal(0)))

    with_cost = [i for i in items if i["profit"] is not None]
    profit = sum((Decimal(i["profit"]) for i in with_cost), Decimal(0))
    revenue_with_cost = sum((Decimal(i["revenue"]) for i in with_cost), Decimal(0))
    return {
        "products": len(items), "qty": sum(i["qty"] for i in items),
        **{k: total(k) for k in ("revenue", "commission", "logistics", "returns", "ads", "storage", "other", "total",
                                 "sales")},
        "not_bought": sum(i["not_bought"] for i in items), "returned_qty": sum(i["returned_qty"] for i in items),
        "cost": _s(sum((Decimal(i["cost"]) for i in with_cost), Decimal(0))), "profit": _s(profit),
        "margin": _s(profit / revenue_with_cost * 100) if revenue_with_cost > 0 else None,
        "missing_cost": sum(1 for i in items if i["cost_missing"]),
    }


async def search_codes(db: AsyncSession, user_id: uuid.UUID) -> dict[str, tuple[str, ...]]:
    """Артикул → SKU Ozon и штрихкод из каталога магазина — для поиска в таблице."""
    rows = await db.execute(select(Product.offer_id, Product.ozon_sku, Product.barcode).where(Product.user_id == user_id))
    out: dict[str, tuple[str, ...]] = {}
    for offer, sku, code in rows.all():
        out[offer] = out.get(offer, ()) + tuple(str(v) for v in (sku, code) if v)
    return out


def filter_rows(items: list[dict], kinds: list[str], low_margin: Decimal, offers: set[str] | None = None) -> list[dict]:
    """Товары фильтра (None — все) и все условия kinds сразу."""
    return [i for i in items if (offers is None or i["offer_id"] in offers) and all(passes(i, k, low_margin) for k in kinds)]


def filter_counts(items: list[dict], low_margin: Decimal, offers: set[str] | None = None) -> dict[str, int]:
    """Сколько товаров у каждого быстрого фильтра — числа у кнопок."""
    scope = filter_rows(items, [], low_margin, offers)
    return {"all": len(scope), **{k: sum(passes(i, k, low_margin) for i in scope) for k in FILTERS}}


CSV_COLUMNS = [
    ("offer_id", "Артикул"), ("name", "Название"), ("sku", "SKU"), ("qty", "Продано, шт."),
    ("revenue", "Выручка, руб."), ("avg_price", "Средняя цена, руб."), ("commission", "Комиссия, руб."),
    ("logistics", "Логистика, руб."), ("returns", "Возвраты и невыкупы, руб."), ("ads", "Реклама, руб."),
    ("storage", "Хранение, руб."), ("other", "Прочие начисления, руб."), ("total", "Начислено Ozon, руб."),
    ("cost", "Себестоимость, руб."), ("profit", "Прибыль до налога, руб."), ("margin", "Маржа, %"),
]


def to_csv(value: dict, rows: list[dict], cost_title: str) -> bytes:
    """CSV для Excel: UTF-8 с BOM, «;», суммы с запятой; в конце — «Не распределено» и итог."""
    def cell(v) -> str:
        if v is None:
            return ""
        if isinstance(v, str) and v.lstrip("-").replace(".", "", 1).isdigit():
            return v.replace(".", ",")
        return str(v)

    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow([cost_title if key == "cost" else title for key, title in CSV_COLUMNS])
    for r in rows:
        w.writerow([cell("нет себестоимости" if key == "cost" and r["cost_missing"] else r[key]) for key, _ in CSV_COLUMNS])
    un = value["unallocated"]
    blank = {key: "" for key, _ in CSV_COLUMNS}
    w.writerow([cell(v) for v in {**blank, "name": "Не распределено (реклама по кампаниям, подписки, хранение без отчёта "
                                                  "о размещении и др.)", "total": un["total"]}.values()])
    t = value["totals"]
    w.writerow([cell(v) for v in {**blank, "name": "Итого за период", "qty": t["qty"], "revenue": t["revenue"],
                                  "commission": t["commission"], "logistics": t["logistics"], "returns": t["returns"],
                                  "ads": t["ads"], "storage": t["storage"], "other": t["other"],
                                  "total": value["period_total"], "cost": t["cost"]}.values()])
    return ("﻿" + out.getvalue()).encode("utf-8")

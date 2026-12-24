"""Цены (шаг 4.2): входные данные калькулятора по товару и расчёт — для страницы цен, панели товара, товаров и акций.

Откуда что (правило 13 — данные продавца, а не владельца):
- себестоимость и её НДС — справочник на сегодня (2.3), НДС поставщика по умолчанию — налоговый профиль;
- комиссия FBO и эквайринг — последний снимок цен Ozon (1.2);
- логистика на 1 шт. — фактические начисления по товару (3.4: логистика / проданные штуки) за 30 дней, товар не
  продавался — за 90; не продавался и тогда — средняя по магазину (оценка); данных нет совсем — «нет данных», а не 0
  (правило 12): Ozon в ценах отдаёт только последнюю милю, без логистики FBO;
- юнит-экономика как у Ozon (шаг 4.2a) — из тех же начислений и окон:
  возвраты и невыкупы на 1 шт. — обратная логистика и обработка возвратов товара (нет продаж — средние по магазину);
  реклама, % от цены — своя реклама товара («Звёздные товары» и др. с артикулом) / его продажи + реклама без товара
  (оплата за клик и за заказ: Ozon начисляет её по кампании) / продажи магазина — делим по доле в продажах, это оценка;
  товар не продавался — вся реклама магазина / его продажи; нет продаж и у магазина — настройка «реклама %»;
  хранение на 1 шт. — хранение товара по отчёту Ozon о размещении / проданные штуки; отчёта нет или товар не
  продавался — всё хранение магазина / проданные штуки (оценка);
  своё значение у товара (product_price_extras: реклама %, хранение) важнее факта;
- целевая маржа — настройка пользователя; налог и НДС — налоговый профиль на сегодня.
Чего не хватает — расчёта нет, а в ответе сказано, что указать.
"""
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import price_calculator as calc
from app.engine.products import acquiring_pct, positive
from app.models.customer_price import CustomerPrice
from app.models.price_extras import ProductPriceExtras
from app.models.product import Product, ProductPrice
from app.models.promotion import Promotion, PromotionProduct
from app.schemas.sync import utc
from app.services import customer_price, product_pnl
from app.services.costs import CostHistory, load_cost_history
from app.services.pnl_cache import cache
from app.services.pnl_service import PnLRequest
from app.services.sync.finance import today_msk
from app.services.sync.products import latest_prices
from app.services.tax_profile import load_profiles, profile_on, supplier_vat_multiplier
from app.services.user_settings import (
    get_settings,
    min_profit,
    price_all,
    price_extra,
    price_settings,
    storage_cap_days,
)

WINDOWS = (30, 90)  # дней продаж для логистики на штуку
LONG_DAYS = 365  # доли выкупа и возвратов магазина — за год (решение владельца 18.12.2026: редкие случаи не раздувают цену)
CENT = Decimal("0.01")

FOR_ALL = "для всех товаров"  # источник значения: «Настройки → Цены» или «Сохранить для всех товаров» (правка 11.11.2026)
MISSING_COST = "Нет себестоимости — укажите её в карточке товара или в справочнике."
MISSING_COMMISSION = "Нет комиссии Ozon — цены товара ещё не загружались из Ozon."
MISSING_LOGISTICS = "Нет данных о логистике: продаж ещё не было — укажите логистику на 1 шт. вручную."


@dataclass(frozen=True)
class Logistics:
    per_unit: Decimal | None
    source: str | None = None  # product | shop | manual | None — нет данных
    days: int | None = None
    qty: int = 0

    @property
    def text(self) -> str:
        if self.source == "product":
            return f"по продажам товара за {self.days} дн. ({self.qty} шт.)"
        if self.source == "shop":
            return f"средняя по магазину за {self.days} дн. — товар не продавался, оценка"
        if self.source == "manual":
            return "указана вручную"
        return "нет данных"


@dataclass(frozen=True)
class Facts:
    """Факт товара по начислениям Ozon за окно продаж (30 дней, не продавался — 90), на 1 проданную шт. (4.2a)."""

    days: int
    qty: int
    returns: Decimal  # возвраты и невыкупы, ₽ на шт.
    storage: Decimal | None  # хранение по отчёту о размещении, ₽ на шт.; None — отчёта за эти дни нет
    ads_pct: Decimal  # своя реклама товара, % от продаж по полной цене (до скидки Ozon)
    not_bought: int = 0
    returned: int = 0
    buyout_pct: Decimal | None = None
    # туда и обратно на одну продажу (правка 16.11.2026): отправки, расходы, выкуп с учётом магазина
    trips: calc.Trips | None = None
    per_sale: calc.PerSale | None = None
    storage_total: Decimal | None = None  # хранение товара за окно по отчёту, ₽
    removal: Decimal = Decimal(0)  # вывоз со склада за окно, ₽ — не вошёл в логистику на продажу (14.12.2026)
    income_share: Decimal | None = None  # доход для налога, доля цены: продажи товара с 1.12.2026; None — их не было
    income_qty: int = 0  # по скольким проданным штукам
    storage_cap_days: int | None = None  # 17.12: хранение на продажу упёрлось в потолок «не больше, чем за N дней»


@dataclass(frozen=True)
class ShopFacts:
    """Магазин за окно: средние на 1 проданную шт. и доли продаж — для товаров без продаж и того, что Ozon по товарам не
    делит (реклама по кампаниям, хранение без отчёта о размещении)."""

    days: int | None = None
    qty: int = 0
    returns: Decimal | None = None
    storage: Decimal | None = None  # всё хранение магазина / проданные шт.
    ads_pct: Decimal | None = None  # вся реклама / продажи
    unattributed_ads_pct: Decimal = Decimal(0)  # реклама без товара / продажи магазина
    storage_by_report: bool = False  # хранение в окне поделено по отчёту о размещении
    trips: calc.Trips | None = None  # отправки магазина за окно — выкуп магазина для товаров с малым числом отправок
    income_share: Decimal | None = None  # доход для налога, доля цены: продажи магазина с 1.12.2026
    long: calc.Trips | None = None  # отправки магазина за год (LONG_DAYS) — доли выкупа и возвратов (18.12.2026)


@dataclass(frozen=True)
class Overrides:
    """Свои значения для расчёта — не сохраняются (реклама и маржа — в настройках, хранение, прочее и доп. расходы
    товара — в product_price_extras: PUT /price/extras/{product_id})."""

    cost: Decimal | None = None
    commission_pct: Decimal | None = None
    acquiring_pct: Decimal | None = None
    ad_pct: Decimal | None = None
    logistics: Decimal | None = None
    storage: Decimal | None = None
    other: Decimal | None = None
    target_margin_pct: Decimal | None = None
    price: Decimal | None = None
    promo_price: Decimal | None = None
    extra_pct: Decimal | None = None
    returns: Decimal | None = None


@dataclass
class Inputs:
    """Входные данные товара и откуда они: что подставлено из Ozon, справочника, настроек — и чего нет."""

    cost: Decimal | None
    supplier_vat: Decimal
    commission_pct: Decimal | None
    acquiring_pct: Decimal
    ad_pct: Decimal
    logistics: Logistics
    storage: Decimal
    other: Decimal
    target_margin_pct: Decimal
    price: Decimal | None
    extra_pct: Decimal = Decimal(0)
    returns: Decimal = Decimal(0)
    facts: Facts | None = None  # факт товара за окно; None — товар не продавался 90 дней
    ad_own_pct: Decimal | None = None  # из рекламы: своя у товара (по факту) и без товара (доля магазина)
    ad_shared_pct: Decimal | None = None
    writeoff_share: Decimal = Decimal(0)  # возвращённого после покупки на 1 продажу — его себестоимость списывается
    income_share: Decimal = Decimal(1)  # доход для налога и НДС, доля цены (24.12.2026)
    sources: dict[str, str] = field(default_factory=dict)  # поле → «из Ozon», «из справочника», «ваше» …
    missing: list[str] = field(default_factory=list)


@dataclass
class PricingContext:
    """Всё для расчёта цен пользователя — загружается один раз на запрос."""

    today: date
    ad_pct: Decimal
    target_margin_pct: Decimal
    tax: calc.UnitTax
    default_vat: Decimal
    history: CostHistory
    prices: dict[uuid.UUID, ProductPrice]
    logistics: dict[str, Logistics]
    shop: Logistics
    min_profit: Decimal = Decimal(0)  # минимальная допустимая прибыль с продажи, ₽ (настройка, шаг 10.26)
    extra_pct: Decimal = Decimal(0)  # доп. расходы магазина, % от цены (настройка, правка 06.11.2026)
    # для всех товаров (правка 11.11.2026): ad_pct, storage, other, extra_pct — None, если не задано
    for_all: dict[str, Decimal | None] = field(default_factory=dict)
    extras: dict[uuid.UUID, ProductPriceExtras] = field(default_factory=dict)  # свои расходы товаров
    facts: dict[str, Facts] = field(default_factory=dict)  # 4.2a: возвраты, хранение, реклама товара
    shop_facts: ShopFacts = field(default_factory=ShopFacts)
    customer: dict[uuid.UUID, CustomerPrice] = field(default_factory=dict)  # 4.3b: цена для покупателя — для показа

    def customer_fields(self, product_id: uuid.UUID) -> dict:
        """Цена для покупателя и СПП от вашей цены (последний снимок цен) — только для показа, в расчёты не входит."""
        snap = self.prices.get(product_id)
        return customer_price.fields(positive(snap.price) if snap else None, self.customer.get(product_id))

    def logistics_for(self, offer_id: str) -> Logistics:
        return self.logistics.get(offer_id) or self.shop

    def ad_for(self, offer_id: str) -> tuple[Decimal, str, Decimal | None, Decimal | None]:
        """Реклама, % от цены: (значение, откуда, своя у товара, без товара). Своя — по факту товара; без товара —
        доля продаж магазина; товар не продавался — вся реклама магазина; данных нет — настройка."""
        own, shop = self.facts.get(offer_id), self.shop_facts
        if own is not None:
            shared = shop.unattributed_ads_pct
            return own.ads_pct + shared, f"по начислениям за {own.days} дн.", own.ads_pct, shared
        if shop.ads_pct is not None:
            return shop.ads_pct, f"средняя по магазину за {shop.days} дн. — товар не продавался", None, None
        return self.ad_pct, "ваша настройка — данных о рекламе ещё нет", None, None

    def storage_for(self, offer_id: str) -> tuple[Decimal, str]:
        own, shop = self.facts.get(offer_id), self.shop_facts
        if own is not None and own.storage is not None:
            return own.storage, f"по отчёту Ozon о размещении за {own.days} дн."
        if shop.storage is not None:
            why = "товар не продавался" if own is None else "отчёта Ozon о размещении за эти дни нет"
            return shop.storage, f"среднее по магазину за {shop.days} дн. — {why}, оценка"
        return Decimal(0), "нет данных"

    def writeoff_for(self, offer_id: str) -> tuple[Decimal, str]:
        """Доля списанного товара на одну продажу (18.12.2026): товар, возвращённый после покупки, не продать снова.
        У товара — его возвраты (мало отправок — с учётом магазина, как выкуп); не продавался — магазин за год."""
        own, shop = self.facts.get(offer_id), self.shop_facts.long or self.shop_facts.trips
        if own is not None and own.per_sale is not None:
            ps = own.per_sale
            if ps.smoothed:
                return ps.returned_per_sale, f"по товару за {own.days} дн. с учётом магазина за год"
            return ps.returned_per_sale, f"по продажам товара за {own.days} дн."
        if shop is not None and shop.sold:
            return Decimal(shop.returned) / shop.sold, "по магазину за год — товар не продавался"
        return Decimal(0), "нет данных"

    def income_share_for(self, offer_id: str) -> tuple[Decimal, str]:
        """Доход для налога и НДС — доля вашей цены, которую платит покупатель (письмо ФНС, решение владельца 24.12.2026).
        Продаж товара меньше MIN_TRIPS — с учётом магазина, как выкуп и возвраты; данных нет — вся цена, с запасом."""
        own, shop = self.facts.get(offer_id), self.shop_facts.income_share
        if own is None or own.income_share is None:
            return (shop, "средняя по магазину") if shop is not None else (Decimal(1), "нет данных")
        if own.income_qty >= calc.MIN_TRIPS or shop is None:
            return own.income_share, "по продажам товара"
        q = Decimal(own.income_qty)
        return (q * own.income_share + (calc.MIN_TRIPS - q) * shop) / calc.MIN_TRIPS, "по товару с учётом магазина"

    def returns_for(self, offer_id: str) -> tuple[Decimal, str]:
        own, shop = self.facts.get(offer_id), self.shop_facts
        if own is not None:
            return own.returns, f"по продажам товара за {own.days} дн."
        if shop.returns is not None:
            return shop.returns, f"среднее по магазину за {shop.days} дн. — товар не продавался"
        return Decimal(0), "нет данных"

    def inputs(self, product: Product, ov: Overrides | None = None) -> Inputs:
        ov = ov or Overrides()
        snap = self.prices.get(product.id)
        record = self.history.record_at(product.offer_id, self.today)
        sources: dict[str, str] = {}

        def pick(name: str, mine, found, found_source: str):
            if mine is not None:
                sources[name] = "ваше значение"
                return mine
            if found is not None:
                sources[name] = found_source
            return found

        cost = pick("cost", ov.cost, Decimal(record.cost_price) if record else None, "из справочника себестоимости")
        vat = Decimal(record.vat_multiplier) if record and record.vat_multiplier is not None else self.default_vat
        commission = pick("commission_pct", ov.commission_pct, snap.commission_pct if snap else None, "из Ozon (FBO)")
        acquiring = pick("acquiring_pct", ov.acquiring_pct, acquiring_pct(snap.acquiring, snap.price) if snap else None,
                         "из Ozon")
        own = self.extras.get(product.id)
        ad_fact, ad_text, ad_own, ad_shared = self.ad_for(product.offer_id)
        every = self.for_all  # для всех товаров (правка 11.11.2026): после своего у товара, до начислений

        def mine_or_all(name: str, value):
            """Своё у товара или «для всех товаров»; ни того ни другого — None."""
            if value is not None:
                sources[name] = "сохранено для товара"
                return value
            if every.get(name) is not None:
                sources[name] = FOR_ALL
                return every[name]
            return None

        ad = ov.ad_pct if ov.ad_pct is not None else mine_or_all("ad_pct", own.ad_pct if own else None)
        if ov.ad_pct is not None:
            sources["ad_pct"] = "ваше значение"
        elif ad is None:
            ad, sources["ad_pct"] = ad_fact, ad_text
        storage = ov.storage if ov.storage is not None else mine_or_all("storage", own.storage if own else None)
        if ov.storage is not None:
            sources["storage"] = "ваше значение"
        elif storage is None:
            storage, sources["storage"] = self.storage_for(product.offer_id)
        returns = pick("returns", ov.returns, None, "")
        if returns is None:
            returns, sources["returns"] = self.returns_for(product.offer_id)
        writeoff, sources["writeoff"] = self.writeoff_for(product.offer_id)
        income_share, sources["income_share"] = self.income_share_for(product.offer_id)
        other = ov.other if ov.other is not None else mine_or_all("other", own.other if own else None)
        if ov.other is not None:
            sources["other"] = "ваше значение"
        extra = ov.extra_pct if ov.extra_pct is not None else mine_or_all("extra_pct", own.extra_pct if own else None)
        if ov.extra_pct is not None:
            sources["extra_pct"] = "ваше значение"
        if extra is None:
            extra = Decimal(0)

        margin = pick("target_margin_pct", ov.target_margin_pct, self.target_margin_pct, "ваша настройка")
        price = pick("price", ov.price, positive(snap.price) if snap else None, "текущая цена в Ozon")
        logistics = (
            Logistics(ov.logistics, "manual") if ov.logistics is not None else self.logistics_for(product.offer_id)
        )
        missing = [
            text for text, absent in (
                (MISSING_COST, cost is None), (MISSING_COMMISSION, commission is None),
                (MISSING_LOGISTICS, logistics.per_unit is None),
            ) if absent
        ]
        return Inputs(
            cost=cost, supplier_vat=vat, commission_pct=commission, acquiring_pct=acquiring or Decimal(0), ad_pct=ad,
            logistics=logistics, storage=storage or Decimal(0), other=other or Decimal(0),
            target_margin_pct=margin, price=price, extra_pct=extra, returns=returns, sources=sources, missing=missing,
            facts=self.facts.get(product.offer_id), ad_own_pct=ad_own, ad_shared_pct=ad_shared,
            writeoff_share=writeoff, income_share=income_share,
        )

    def params(self, inputs: Inputs) -> calc.PriceParams | None:
        if inputs.missing:
            return None
        return calc.PriceParams(
            cost=inputs.cost, supplier_vat=inputs.supplier_vat, commission_pct=inputs.commission_pct,
            acquiring_pct=inputs.acquiring_pct, ad_pct=inputs.ad_pct, logistics=inputs.logistics.per_unit,
            storage=inputs.storage, other=inputs.other, target_margin_pct=inputs.target_margin_pct, tax=self.tax,
            extra_pct=inputs.extra_pct, returns=inputs.returns, writeoff_share=inputs.writeoff_share,
            income_share=inputs.income_share,
        )

    def product_params(self, product: Product) -> calc.PriceParams | None:
        return self.params(self.inputs(product))


def _unit(amount: str | None, qty: int) -> Decimal:
    """Расход на штуку: в начислениях он со знаком минус; не меньше 0."""
    return max(-Decimal(amount or 0) / qty, Decimal(0)).quantize(CENT, ROUND_HALF_UP)


def _share(amount: Decimal, sales: Decimal) -> Decimal:
    """Расход в % от продаж: 0, если продаж в рублях нет."""
    return max(-amount / sales * 100, Decimal(0)).quantize(CENT, ROUND_HALF_UP) if sales > 0 else Decimal(0)


def _income_share(row: dict) -> Decimal | None:
    """Доход для налога ÷ полная цена по продажам с 1.12.2026; таких продаж нет — None, а не 0."""
    full = _d(row.get("new_full"))
    return _d(row.get("new_income")) / full if full > 0 else None


def _d(value) -> Decimal:
    return Decimal(value or 0)


def _trips(sold: int, not_bought: int, returned: int, forward, back) -> calc.Trips:
    """Отправки и расходы по начислениям: суммы там со знаком минус — здесь расходы, не меньше 0."""
    return calc.Trips(sold, not_bought, returned, max(-_d(forward), Decimal(0)), max(-_d(back), Decimal(0)))


async def load_logistics(
    db: AsyncSession, user_id: uuid.UUID, offers: set[str], today: date, cap_days: int | None = None
) -> tuple[dict[str, Logistics], Logistics, dict[str, Facts], ShopFacts]:
    """Логистика, возвраты, хранение и реклама по товарам и в среднем по магазину: 30 дней, кому не хватило — 90.
    «Не хватило» — нет продаж или меньше `MIN_TRIPS` отправок за 30 дней (правка 16.11.2026): тогда 90 дней.
    Логистика и возвраты товара — на одну продажу: расход на отправку × отправок на продажу, выкуп при малом числе
    отправок и за 90 дней — с учётом магазина (`engine/price_calculator.per_sale`)."""
    cand: dict[str, dict[int, tuple[dict, bool]]] = {}  # артикул → окно → (строка прибыли по товарам, хранение по отчёту)
    shop = Logistics(None)
    shop_facts = ShopFacts()

    def enough(offer: str) -> bool:
        item = cand.get(offer, {}).get(WINDOWS[0], (None,))[0]
        return item is not None and item["qty"] + item.get("not_bought", 0) >= calc.MIN_TRIPS

    for days in WINDOWS:
        if shop.per_unit is not None and all(enough(o) for o in offers):
            break
        data = await product_pnl.compute(db, user_id, PnLRequest(today - timedelta(days=days), today - timedelta(days=1)))
        by_report = bool((data.get("storage") or {}).get("has_report"))
        for item in data["items"]:
            if item["qty"] > 0:
                cand.setdefault(item["offer_id"], {})[days] = (item, by_report)
        totals = data["totals"]
        if shop.per_unit is None and totals["qty"] > 0:
            qty, un = totals["qty"], data["unallocated"].get("by_group") or {}
            sales = _d(totals.get("full_sales") or totals.get("sales"))  # по полной цене — на неё доля и умножается
            logistics = str(_d(totals["logistics"]) - _d(totals.get("removal_logistics")))  # без вывоза со склада
            shop = Logistics(_unit(logistics, qty), "shop", days, qty)
            back = str(_d(totals.get("returns")) + _d(un.get("returns")))
            shop_facts = ShopFacts(
                days=days, qty=qty, returns=_unit(back, qty),
                storage=_unit(str(_d(totals.get("storage")) + _d(un.get("storage"))), qty),
                ads_pct=_share(_d(totals.get("ads")) + _d(un.get("ads")), sales),
                unattributed_ads_pct=_share(_d(un.get("ads")), sales), storage_by_report=by_report,
                income_share=_income_share(totals),
                trips=_trips(qty, totals.get("not_bought", 0), totals.get("returned_qty", 0), logistics, back),
            )
    long = await shop_long_trips(db, user_id, today)
    if long is not None:
        shop_facts = replace(shop_facts, long=long)
    blend = long or shop_facts.trips  # с чем смешивать товар с малым числом отправок — магазин за год
    by_offer: dict[str, Logistics] = {}
    facts: dict[str, Facts] = {}
    for offer, windows in cand.items():
        days = WINDOWS[0] if enough(offer) else max(windows)  # мало отправок за 30 дней — самое длинное окно
        item, by_report = windows[days]
        qty = item["qty"]
        removal = max(-_d(item.get("removal_logistics")), Decimal(0))  # вывоз со склада — не расход на продажу
        forward = _d(item["logistics"]) + removal
        trips = _trips(qty, item.get("not_bought", 0), item.get("returned_qty", 0), forward, item.get("returns"))
        ps = calc.per_sale(trips, blend)
        by_offer[offer] = Logistics(ps.logistics, "product", days, qty)
        storage_total = max(-_d(item.get("storage")), Decimal(0)) if by_report else None
        storage, capped = storage_per_sale(storage_total, qty, days, cap_days)
        facts[offer] = Facts(
            days=days, qty=qty, returns=ps.returns, storage=storage, storage_cap_days=cap_days if capped else None,
            ads_pct=_share(_d(item.get("ads")), _d(item.get("full_sales") or item.get("sales"))),
            not_bought=trips.not_bought, returned=trips.returned,
            income_share=_income_share(item), income_qty=int(item.get("new_qty") or 0),
            buyout_pct=Decimal(item["buyout_pct"]) if item.get("buyout_pct") is not None else None,
            trips=trips, per_sale=ps, storage_total=storage_total, removal=removal,
        )
    return by_offer, shop, facts, shop_facts


async def shop_long_trips(db: AsyncSession, user_id: uuid.UUID, today: date) -> calc.Trips | None:
    """Отправки магазина за год (сколько есть данных): продано, невыкуплено, вернули после покупки, расходы туда (без
    вывоза со склада) и обратно — доли выкупа и возвратов для всех товаров (решение владельца 18.12.2026). Считается
    раз в сутки (`cache.daily`): год прибыли по товарам после каждой синхронизации нагружал бы сервер."""
    async def build() -> dict:
        data = await product_pnl.compute(
            db, user_id, PnLRequest(today - timedelta(days=LONG_DAYS), today - timedelta(days=1)))
        t, un = data["totals"], data["unallocated"].get("by_group") or {}
        return {"sold": t["qty"], "not_bought": t.get("not_bought", 0), "returned": t.get("returned_qty", 0),
                "forward": str(_d(t["logistics"]) - _d(t.get("removal_logistics"))),
                "back": str(_d(t.get("returns")) + _d(un.get("returns")))}

    raw = await cache.daily(user_id, "shop-trips", today, build)
    if not raw["sold"]:
        return None
    return _trips(raw["sold"], raw["not_bought"], raw["returned"], raw["forward"], raw["back"])


def storage_per_sale(total: Decimal | None, qty: int, days: int, cap_days: int | None) -> tuple[Decimal | None, bool]:
    """Хранение на одну продажу: всё хранение товара за окно ÷ проданные, но не больше хранения за `cap_days` дней
    (правка 17.12.2026) — у товара, который продаётся реже раза в `cap_days` дней. (Хранение, упёрлось ли в потолок.)"""
    if total is None:
        return None, False
    per_sale = total / qty
    if cap_days and days > 0:
        cap = total / days * cap_days
        if cap < per_sale:
            return cap.quantize(CENT, ROUND_HALF_UP), True
    return per_sale.quantize(CENT, ROUND_HALF_UP), False


async def load(db: AsyncSession, user_id: uuid.UUID, products: list[Product] | None = None) -> PricingContext:
    if products is None:
        products = list((await db.execute(select(Product).where(Product.user_id == user_id))).scalars())
    today = today_msk()
    row = profile_on(await load_profiles(db, user_id), today)
    s = await get_settings(db, user_id)
    ad, margin = price_settings(s)
    extras = await load_extras(db, user_id, [p.id for p in products])
    by_offer, shop, facts, shop_facts = await load_logistics(db, user_id, {p.offer_id for p in products}, today,
                                                             storage_cap_days(s))
    return PricingContext(
        today=today, ad_pct=ad, target_margin_pct=margin,
        tax=calc.unit_tax(row.to_engine() if row else None, today),
        default_vat=await supplier_vat_multiplier(db, user_id, today), history=await load_cost_history(db, user_id),
        prices=await latest_prices(db, [p.id for p in products]), logistics=by_offer, shop=shop,
        min_profit=min_profit(s), extra_pct=price_extra(s), for_all=price_all(s), extras=extras, facts=facts,
        shop_facts=shop_facts, customer=await customer_price.latest(db, [p.id for p in products]),
    )


async def load_extras(db: AsyncSession, user_id: uuid.UUID, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, ProductPriceExtras]:
    """Свои расходы товаров (хранение, прочее, доп. %) — одним запросом."""
    if not product_ids:
        return {}
    rows = await db.scalars(select(ProductPriceExtras).where(
        ProductPriceExtras.user_id == user_id, ProductPriceExtras.product_id.in_(product_ids)))
    return {r.product_id: r for r in rows}


async def current_promotions(
    db: AsyncSession, user_id: uuid.UUID, product_id: uuid.UUID | None = None
) -> dict[uuid.UUID, list[tuple[PromotionProduct, Promotion]]]:
    """Текущее участие: товар среди участников акции, которая ещё не закончилась."""
    q = (
        select(PromotionProduct, Promotion)
        .join(Promotion, Promotion.id == PromotionProduct.promotion_id)
        .where(
            Promotion.user_id == user_id, PromotionProduct.is_active.is_(True), PromotionProduct.left_at.is_(None),
            or_(Promotion.date_to.is_(None), Promotion.date_to >= datetime.now(timezone.utc)),
        )
        .order_by(Promotion.date_to, Promotion.title)
    )
    if product_id:
        q = q.where(PromotionProduct.product_id == product_id)
    out: dict[uuid.UUID, list[tuple[PromotionProduct, Promotion]]] = {}
    for r, promo in await db.execute(q):
        out.setdefault(r.product_id, []).append((r, promo))
    return out


# ── расчёт товара: панель и POST /price/calculate ──
def _saved(own: ProductPriceExtras | None) -> dict | None:
    """Что сохранено для товара (пусто — ничего своего)."""
    if own is None or all(v is None for v in (own.storage, own.other, own.extra_pct, own.ad_pct)):
        return None
    return {"storage": own.storage, "other": own.other, "extra_pct": own.extra_pct, "ad_pct": own.ad_pct,
            "note": own.note}


def _facts(ctx: PricingContext, inputs: Inputs) -> dict:
    """Факт по начислениям для подсказок в расчёте: окно, выкуп, из чего реклама; что Ozon по товарам не делит."""
    f, shop = inputs.facts, ctx.shop_facts
    return {
        "days": f.days if f else shop.days, "qty": f.qty if f else 0, "own": f is not None,
        "not_bought": f.not_bought if f else 0, "returned": f.returned if f else 0,
        "buyout_pct": f.buyout_pct if f else None,
        "ad_own_pct": inputs.ad_own_pct, "ad_shared_pct": inputs.ad_shared_pct,
        "storage_by_report": shop.storage_by_report, "shop_storage": shop.storage, "shop_returns": shop.returns,
        "shop_ads_pct": shop.ads_pct,
        "buyout_used_pct": _pct(f.per_sale.buyout) if f and f.per_sale else None,
        "shop_buyout_pct": _pct(f.per_sale.shop_buyout) if f and f.per_sale and f.per_sale.shop_buyout is not None else None,
        "smoothed": bool(f and f.per_sale and f.per_sale.smoothed),
    }


def _pct(share: Decimal) -> Decimal:
    return (share * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)


def _breakdown(b: calc.Breakdown | None) -> dict | None:
    return None if b is None else vars(b).copy()


def calculate(ctx: PricingContext, product: Product, ov: Overrides | None = None, promo_price: Decimal | None = None,
              what_if: list[Decimal] | None = None) -> dict:
    """Расчёт товара; what_if — «а если поставить …» (10.15): разбор цены при каждой из этих цен; explain — «?» у строк
    разбора (16.11.2026)."""
    from app.services.price_explain import explain  # подсказки знают типы этого модуля — импорт внутри
    inputs = ctx.inputs(product, ov)
    params = ctx.params(inputs)
    promo = ov.promo_price if ov and ov.promo_price is not None else promo_price
    result = None
    if params is not None:
        r = calc.calculate(params, inputs.price, promo, ctx.min_profit)
        result = {
            "min_price": r.min_price, "min_error": r.min_error, "target_price": r.target_price,
            "target_error": r.target_error, "profitable": r.profitable,
            "floor_price": r.floor_price, "floor_ok": r.floor_ok, "min_profit": ctx.min_profit or None,
            "current": _breakdown(r.current), "promo": _breakdown(r.promo),
            "what_if": [_breakdown(calc.breakdown(params, p)) for p in (what_if or [])],
            "explain": explain(ctx, inputs, r.current) if r.current else {},
        }
    return {
        "inputs": {
            "cost": inputs.cost, "supplier_vat": inputs.supplier_vat,
            "cost_with_vat": None if inputs.cost is None else (inputs.cost * inputs.supplier_vat).quantize(CENT, ROUND_HALF_UP),
            "commission_pct": inputs.commission_pct, "acquiring_pct": inputs.acquiring_pct, "ad_pct": inputs.ad_pct,
            "logistics": inputs.logistics.per_unit, "logistics_source": inputs.logistics.source,
            "logistics_text": inputs.logistics.text, "storage": inputs.storage, "other": inputs.other,
            "extra_pct": inputs.extra_pct, "shop_extra_pct": ctx.extra_pct, "returns": inputs.returns,
            "for_all": ctx.for_all,
            "saved": _saved(ctx.extras.get(product.id)), "facts": _facts(ctx, inputs),
            "target_margin_pct": inputs.target_margin_pct, "price": inputs.price, "promo_price": promo,
            "sources": inputs.sources,
        },
        "tax": {"title": ctx.tax.title, "known": ctx.tax.known, "notes": list(ctx.tax.notes),
                "profit_tax_pct": ctx.tax.profit_tax_pct},
        "missing": inputs.missing,
        "result": result,
    }


# ── таблица цен и подсказки ──
BELOW_MIN, BELOW_TARGET, NO_DATA, PROMO_LOSS = "below_min", "below_target", "no_data", "promo_loss"
FILTERS = (BELOW_MIN, BELOW_TARGET, NO_DATA, PROMO_LOSS)
SORTS = ("offer_id", "price", "customer_price", "min_price", "target_price", "margin", "promo_margin", "gap")


def table_row(ctx: PricingContext, product: Product, promos: list[tuple[PromotionProduct, Promotion]]) -> dict:
    inputs = ctx.inputs(product)
    params = ctx.params(inputs)
    price = inputs.price
    promo_rows = sorted(
        ((r, p) for r, p in promos if r.action_price is not None and r.action_price > 0), key=lambda rp: rp[0].action_price
    )
    worst = promo_rows[0] if promo_rows else None  # самая низкая цена в акциях — самая низкая маржа
    min_price = target_price = margin = profit = promo_margin = None
    errors: list[str] = []
    if params is not None:
        r = calc.calculate(params, price, worst[0].action_price if worst else None)
        min_price, target_price = r.min_price, r.target_price
        errors = [e for e in (r.min_error, r.target_error) if e]
        if r.current:
            margin, profit = r.current.margin, r.current.profit
        if r.promo:
            promo_margin = r.promo.margin
    return {
        "id": product.id, "offer_id": product.offer_id, "name": product.name, "ozon_sku": product.ozon_sku,
        "is_archived": product.is_archived, "price": price, "min_price": min_price, "target_price": target_price,
        **ctx.customer_fields(product.id),
        "margin": margin, "unit_profit": profit,
        "below_min": price is not None and min_price is not None and price < min_price,
        "below_target": price is not None and target_price is not None and min_price is not None
        and min_price <= price < target_price,
        "gap_pct": None if price is None or min_price is None or min_price <= 0
        else ((price - min_price) / min_price * 100).quantize(Decimal("0.1"), ROUND_HALF_UP),
        "promo": None if worst is None else {
            "id": worst[1].id, "title": worst[1].title, "action_price": worst[0].action_price, "margin": promo_margin,
            "count": len(promo_rows), "added_automatically": worst[0].added_automatically,
            "date_to": utc(worst[1].date_to),
        },
        "logistics": inputs.logistics.per_unit, "logistics_source": inputs.logistics.source,
        "missing": inputs.missing, "errors": errors,
    }


def passes(row: dict, filters: set[str]) -> bool:
    checks = {
        BELOW_MIN: row["below_min"],
        BELOW_TARGET: row["below_target"],
        NO_DATA: bool(row["missing"]) or row["min_price"] is None,
        PROMO_LOSS: row["promo"] is not None and row["promo"]["margin"] is not None and row["promo"]["margin"] < 0,
    }
    return all(checks[f] for f in filters)


def _sort_key(sort: str):
    if sort == "promo_margin":
        return lambda r: r["promo"]["margin"] if r["promo"] else None
    if sort == "gap":
        return lambda r: r["gap_pct"]
    if sort == "offer_id":
        return lambda r: r["offer_id"].lower()
    return lambda r: r[sort]


def sort_rows(rows: list[dict], sort: str, order: str) -> list[dict]:
    """Пустые значения — в конце в обе стороны, при равных — по артикулу."""
    key = _sort_key(sort)
    by_offer = sorted(rows, key=lambda r: r["offer_id"].lower())
    filled = [r for r in by_offer if key(r) is not None]
    return sorted(filled, key=key, reverse=order == "desc") + [r for r in by_offer if key(r) is None]


async def table(db: AsyncSession, user_id: uuid.UUID, archived: bool = False) -> tuple[list[dict], PricingContext]:
    products = list((await db.execute(
        select(Product).where(Product.user_id == user_id, Product.is_archived.is_(archived))
    )).scalars())
    ctx = await load(db, user_id, products)
    promos = await current_promotions(db, user_id)
    return [table_row(ctx, p, promos.get(p.id, [])) for p in products], ctx


def counts(rows: list[dict]) -> dict:
    return {"all": len(rows), **{f: sum(passes(r, {f}) for r in rows) for f in FILTERS}}


def suggestions(rows: list[dict], limit: int) -> dict:
    """Самые убыточные — цена ниже минимальной, хуже маржа — выше; недооценённые — цена между минимальной и
    целевой, сильнее всего отстаёт от целевой — выше. У каждой — до какой цены поднять и сколько это даст с штуки."""
    loss = sorted((r for r in rows if r["below_min"]), key=lambda r: (r["margin"], r["offer_id"]))
    under = sorted(
        (r for r in rows if r["below_target"]),
        key=lambda r: (-(r["target_price"] - r["price"]) / r["price"], r["offer_id"]),
    )

    def item(r: dict, to: Decimal) -> dict:
        return {"id": r["id"], "offer_id": r["offer_id"], "name": r["name"], "price": r["price"],
                "min_price": r["min_price"], "target_price": r["target_price"], "margin": r["margin"],
                "raise_to": to, "raise_pct": ((to - r["price"]) / r["price"] * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)}

    return {
        "loss": [item(r, r["min_price"]) for r in loss[:limit]], "loss_count": len(loss),
        "underpriced": [item(r, r["target_price"]) for r in under[:limit]], "underpriced_count": len(under),
    }

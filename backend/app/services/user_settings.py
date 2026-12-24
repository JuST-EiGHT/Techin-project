"""Основные настройки пользователя. Строки ещё нет — значения по умолчанию."""
import uuid
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import abc
from app.engine import anomaly_detector as anomalies
from app.engine.stocks import DEFAULT_THRESHOLDS, Thresholds
from app.engine.supply_planner import DEFAULT_LEAD_TIME_DAYS, DEFAULT_SAFETY_DAYS, DEFAULT_TARGET_DAYS
from app.models.user_settings import (
    DEFAULT_AD_PCT,
    DEFAULT_SUPPLIER_PAYMENT,
    DEFAULT_TARGET_MARGIN_PCT,
    DEFAULT_THEME,
    UserSettings,
)


def defaults(user_id: uuid.UUID) -> UserSettings:
    return UserSettings(user_id=user_id, theme=DEFAULT_THEME, supplier_payment=DEFAULT_SUPPLIER_PAYMENT)


async def get_settings(db: AsyncSession, user_id: uuid.UUID) -> UserSettings:
    """Настройки для чтения (в сессию не добавляются, если строки нет)."""
    return await db.get(UserSettings, user_id) or defaults(user_id)


def price_settings(s: UserSettings) -> tuple[Decimal, Decimal]:
    """Реклама, % от цены, и целевая маржа, % — для калькулятора цены (шаг 4.2); не заданы — по умолчанию."""
    ad = DEFAULT_AD_PCT if s.price_ad_pct is None else Decimal(s.price_ad_pct)
    margin = DEFAULT_TARGET_MARGIN_PCT if s.price_target_margin_pct is None else Decimal(s.price_target_margin_pct)
    return ad, margin


def price_extra(s: UserSettings) -> Decimal:
    """Доп. расходы магазина, % от цены, — для всех товаров (правка 06.11.2026); не заданы — 0."""
    return Decimal(0) if s.price_extra_pct is None else Decimal(s.price_extra_pct)


def price_all(s: UserSettings) -> dict[str, Decimal | None]:
    """Расходы для всех товаров (правка 11.11.2026): реклама %, хранение и прочее на 1 шт., доп. расходы %; пусто — None
    (реклама и хранение — по начислениям, прочее и доп. — 0)."""
    def d(v):
        return None if v is None else Decimal(v)

    return {"ad_pct": d(s.price_ad_all_pct), "storage": d(s.price_storage_rub), "other": d(s.price_other_rub),
            "extra_pct": d(s.price_extra_pct)}


DEFAULT_STORAGE_CAP_DAYS = 30


def storage_cap_days(s: UserSettings) -> int:
    """Потолок хранения в расчёте цены (решение владельца 17.12.2026): на одну продажу — не больше хранения товара за
    столько дней; не задан — 30. Товар, который продаётся реже, не тянет на цену месяцы хранения: это вопрос остатка и
    вывоза, а не цены."""
    return DEFAULT_STORAGE_CAP_DAYS if s.price_storage_cap_days is None else s.price_storage_cap_days


def stock_thresholds(s: UserSettings) -> Thresholds:
    """Пороги статуса остатка (шаг 5.1); не заданы — 7 / 14 / 60 дней."""
    d = DEFAULT_THRESHOLDS
    return Thresholds(
        critical=d.critical if s.stock_critical_days is None else s.stock_critical_days,
        low=d.low if s.stock_low_days is None else s.stock_low_days,
        excess=d.excess if s.stock_excess_days is None else s.stock_excess_days,
    )


async def load_thresholds(db: AsyncSession, user_id: uuid.UUID) -> Thresholds:
    return stock_thresholds(await get_settings(db, user_id))


DEFAULT_HIDE_DAYS = 7


def recommendation_hide_days(s: UserSettings) -> int:
    """«Скрыть» рекомендацию — на сколько дней (шаг 10.6); не задано — 7."""
    return DEFAULT_HIDE_DAYS if s.recommendation_hide_days is None else s.recommendation_hide_days


def abc_bounds(s: UserSettings) -> abc.Bounds:
    """Границы ABC-групп, % накопленной доли (шаг 10.10); не заданы — 80 и 95."""
    return abc.Bounds(abc.DEFAULT_A if s.abc_a_pct is None else Decimal(s.abc_a_pct),
                      abc.DEFAULT_B if s.abc_b_pct is None else Decimal(s.abc_b_pct))


def check_abc_bounds(current: UserSettings, changes: dict) -> None:
    a = changes.get("abc_a_pct", current.abc_a_pct)
    b = changes.get("abc_b_pct", current.abc_b_pct)
    a = abc.DEFAULT_A if a is None else Decimal(a)
    b = abc.DEFAULT_B if b is None else Decimal(b)
    if a >= b:
        raise SettingsError("Граница группы A должна быть меньше границы группы B: например, 80 и 95 %")


def supply_params(s: UserSettings) -> tuple[int, int]:
    """Поставки (шаг 5.2): запас после поставки и дней в пути; не заданы — 45 и 7 (engine/supply_planner)."""
    target = DEFAULT_TARGET_DAYS if s.supply_target_days is None else s.supply_target_days
    lead = DEFAULT_LEAD_TIME_DAYS if s.supply_lead_time_days is None else s.supply_lead_time_days
    return target, lead


DEFAULT_DEMAND_DAYS = 30


def supply_demand_days(s: UserSettings) -> int:
    """Период планирования поставок (шаг 10.26): спрос — по заказам за столько дней; не задан — 30."""
    return DEFAULT_DEMAND_DAYS if s.supply_demand_days is None else s.supply_demand_days


def min_profit(s: UserSettings) -> Decimal:
    """Минимальная допустимая прибыль с продажи, ₽ (шаг 10.26); не задана — 0 (минимальная цена — без убытка)."""
    return Decimal(0) if s.min_profit_rub is None else Decimal(s.min_profit_rub)


def supply_min_qty(s: UserSettings) -> int:
    """Минимум в поставке в кластер, шт. (коробка; с 20.11 — на всю поставку, а не на каждый товар); не задан — 6."""
    from app.engine.supply_planner import DEFAULT_MIN_QTY

    return DEFAULT_MIN_QTY if s.supply_min_qty is None else s.supply_min_qty


def supply_topup_days(s: UserSettings) -> int:
    """Довозить поставку в кластер до минимума, если запаса хватит не больше чем на столько дней (правка 20.11); не
    задано — 60."""
    from app.engine.supply_planner import DEFAULT_TOPUP_DAYS

    return DEFAULT_TOPUP_DAYS if s.supply_topup_days is None else s.supply_topup_days


def supply_ozon_days(s: UserSettings) -> int:
    """Рекомендация Ozon — на сколько дней (правка 16.11): как «Частота поставки» в «Настроить рекомендации» кабинета
    Ozon, чтобы цифры совпали с кабинетом; не задано — 28 (раз в 4 недели)."""
    from app.services.sync.supply_recs import DEFAULT_SUPPLY_DAYS, SUPPLY_PERIODS

    return s.supply_ozon_days if s.supply_ozon_days in SUPPLY_PERIODS else DEFAULT_SUPPLY_DAYS


def supply_cluster_warehouses(s: UserSettings) -> dict[str, int]:
    """Склад кластера, куда везти (10.18a): {ключ кластера: id склада Ozon}; нет кластера — склад выберет Ozon."""
    return {str(k): int(v) for k, v in (s.supply_cluster_warehouses or {}).items() if v}


def discount_rule_margin(s: UserSettings) -> Decimal | None:
    """Заявки на скидку (шаг 4.3a): «одобрили бы по правилу „маржа ≥ X %“» — порог; не задан — подсказки нет."""
    return None if s.discount_rule_margin_pct is None else _plain(s.discount_rule_margin_pct)


def supply_safety_days(s: UserSettings) -> int:
    """Страховой запас для поставок (шаг 10.18), дней; не задан — 0."""
    return DEFAULT_SAFETY_DAYS if s.supply_safety_days is None else s.supply_safety_days


# пороги аномалий (шаг 7.1): поле настроек → поле engine/anomaly_detector.Thresholds
ANOMALY_FIELDS = {
    "anomaly_sales_drop_pct": "sales_drop", "anomaly_sales_drop_red_pct": "sales_drop_red",
    "anomaly_sales_growth_pct": "sales_growth", "anomaly_price_pct": "price", "anomaly_price_red_pct": "price_red",
    "anomaly_commission_pp": "commission_pp", "low_margin_pct": "low_margin", "anomaly_payout_diff_pct": "payout_diff",
    "anomaly_cash_gap_days": "cash_gap_days", "anomaly_uncategorized_days": "uncategorized_days",
    "anomaly_sync_stale_hours": "sync_stale_hours", "anomaly_data_gap_days": "data_gap_days",
    "anomaly_discount_expiry_hours": "discount_expiry_hours",
}


def _plain(v) -> Decimal:
    """Без хвостовых нулей: 3.00 из Postgres и 3 из SQLite — одинаково «3», 12.50 — «12.5»."""
    d = Decimal(v)
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize()


def low_margin(s: UserSettings) -> Decimal:
    """Порог «низкой маржи», % — акции, страница товаров, прибыль по товарам, аномалия «маржа ниже порога»."""
    return anomalies.DEFAULT_THRESHOLDS.low_margin if s.low_margin_pct is None else _plain(s.low_margin_pct)


async def load_low_margin(db: AsyncSession, user_id: uuid.UUID) -> Decimal:
    return low_margin(await get_settings(db, user_id))


def anomaly_thresholds(s: UserSettings) -> anomalies.Thresholds:
    """Пороги аномалий пользователя; не заданные — по умолчанию (BUSINESS_LOGIC §7). Дни запаса — пороги остатков (5.1)."""
    d = anomalies.DEFAULT_THRESHOLDS
    values = {attr: getattr(d, attr) if getattr(s, f) is None else getattr(s, f) for f, attr in ANOMALY_FIELDS.items()}
    values["commission_pp"] = _plain(values["commission_pp"])
    values["low_margin"] = _plain(values["low_margin"])
    stock = stock_thresholds(s)
    return anomalies.Thresholds(**values, stock_critical=stock.critical, stock_low=stock.low, stock_excess=stock.excess)


class SettingsError(Exception):
    """Настройка не подходит. Текст — для пользователя."""


def supplier_changes(current: UserSettings, changes: dict) -> dict:
    """«Откуда товар»: отсрочка нужна только у закупки с отсрочкой, у остальных вариантов — сбрасывается."""
    payment = changes.get("supplier_payment", current.supplier_payment)
    if payment != "deferred":
        return {**changes, "supplier_deferral_days": None}
    days = changes.get("supplier_deferral_days") or current.supplier_deferral_days
    if not days:
        raise SettingsError("Укажите отсрочку оплаты поставщику — через сколько дней после закупки платите")
    return {**changes, "supplier_deferral_days": days}


STOCK_FIELDS = {"stock_critical_days": "critical", "stock_low_days": "low", "stock_excess_days": "excess"}


def check_thresholds(current: UserSettings, changes: dict) -> None:
    """Пороги остатков после изменения: от 1 до 365 дней, по возрастанию. Не переданные — как сейчас."""
    now = stock_thresholds(current)
    after = Thresholds(**{attr: changes.get(field, getattr(now, attr)) for field, attr in STOCK_FIELDS.items()})
    if error := after.error():
        raise SettingsError(error)


def check_anomaly_thresholds(current: UserSettings, changes: dict) -> None:
    """Пороги аномалий после изменения: жёлтый меньше красного. Не переданные — как сейчас."""
    now = anomaly_thresholds(current)
    after = anomalies.Thresholds(**{**vars(now), **{ANOMALY_FIELDS[f]: v for f, v in changes.items() if f in ANOMALY_FIELDS}})
    if error := after.error():
        raise SettingsError(error)


async def update_settings(db: AsyncSession, user_id: uuid.UUID, changes: dict) -> UserSettings:
    current = await db.get(UserSettings, user_id)
    if "supplier_payment" in changes or "supplier_deferral_days" in changes:
        changes = supplier_changes(current or defaults(user_id), changes)
    if STOCK_FIELDS.keys() & changes.keys():
        check_thresholds(current or defaults(user_id), changes)
    if ANOMALY_FIELDS.keys() & changes.keys():
        check_anomaly_thresholds(current or defaults(user_id), changes)
    if {"abc_a_pct", "abc_b_pct"} & changes.keys():
        check_abc_bounds(current or defaults(user_id), changes)
    if current is None:
        current = defaults(user_id)
        db.add(current)
    for field, value in changes.items():
        setattr(current, field, value)
    await db.commit()
    return current

import uuid
from datetime import datetime

from decimal import Decimal

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, Numeric, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

THEMES = ("dark", "light", "system")
DEFAULT_THEME = "light"  # решение владельца 12.11.2026 (было "dark")
# «Откуда товар» (шаги 3.3, 3.8): upfront — закупаю и плачу при закупке, after_sale — поставщик получает деньги после
# продажи, deferred — закупка с отсрочкой N дней, own_production — своё производство, mixed — по-разному
SUPPLIER_PAYMENTS = ("upfront", "after_sale", "deferred", "own_production", "mixed")
DEFAULT_SUPPLIER_PAYMENT = "upfront"
COST_LABELS = {
    "upfront": "Себестоимость с НДС",
    "after_sale": "Долг поставщику",
    "deferred": "Себестоимость с НДС",
    "own_production": "Себестоимость производства",
    "mixed": "Себестоимость с НДС",
}
MAX_DEFERRAL_DAYS = 365
# Калькулятор цены (шаг 4.2): не задано — шаблон по умолчанию. Реклама — 0: свою долю продавец знает сам
# (цифры магазина владельца из BUSINESS_LOGIC §4 — не умолчания); целевая маржа — ориентир, который легко поменять.
DEFAULT_AD_PCT = Decimal(0)
DEFAULT_TARGET_MARGIN_PCT = Decimal(20)


class UserSettings(Base):
    """Основные настройки сервиса пользователя (шаг 0.5). Нет строки — значения по умолчанию.

    Налог и НДС — не здесь, а в налоговом профиле (`tax_profiles`, шаг 2.5).
    """

    __tablename__ = "user_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    theme: Mapped[str] = mapped_column(String(8), nullable=False, default=DEFAULT_THEME)
    # «Откуда товар»: подпись себестоимости в P&L (шаг 3.3), статьи планирования (3.8), генератор оплаты
    # поставщику в платёжном календаре (3.9)
    supplier_payment: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DEFAULT_SUPPLIER_PAYMENT, server_default=DEFAULT_SUPPLIER_PAYMENT
    )
    supplier_deferral_days: Mapped[int | None] = mapped_column(Integer)  # отсрочка оплаты — только у deferred
    # калькулятор цены (шаг 4.2): реклама, % от цены, и целевая маржа, %; пусто — по умолчанию
    price_ad_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    price_target_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # доп. расходы магазина, % от цены, для всех товаров (правка 06.11.2026); пусто — 0. У товара — свои (product_price_extras)
    price_extra_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # для всех товаров — вместо начислений (правка 11.11.2026): реклама, % от цены, хранение и прочее на 1 шт., ₽;
    # пусто — реклама и хранение по начислениям Ozon (4.2a), прочее — 0. Своё у товара — важнее
    price_ad_all_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    price_storage_rub: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price_other_rub: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # потолок хранения в расчёте цены (правка 17.12.2026): на одну продажу — не больше хранения за столько дней; пусто — 30
    price_storage_cap_days: Mapped[int | None] = mapped_column(Integer)
    # пороги статуса остатка, дней запаса (шаг 5.1); пусто — 7 / 14 / 60 (engine/stocks.Thresholds)
    stock_critical_days: Mapped[int | None] = mapped_column(Integer)
    stock_low_days: Mapped[int | None] = mapped_column(Integer)
    stock_excess_days: Mapped[int | None] = mapped_column(Integer)
    # параметры отчёта «Кандидаты на вывоз» (шаг 5.1): вывезти всего, шт. (пусто — без ограничения), оставлять в
    # кластере у товара без продаж и у продающегося (пусто — 2 и 10, engine/withdrawal); исключённые кластеры — id
    # кластеров Ozon строками (пусто — ни один: СПб у владельца — его настройка, не умолчание)
    withdrawal_total: Mapped[int | None] = mapped_column(Integer)
    withdrawal_keep_cluster: Mapped[int | None] = mapped_column(Integer)
    withdrawal_keep_selling: Mapped[int | None] = mapped_column(Integer)
    withdrawal_excluded_clusters: Mapped[list | None] = mapped_column(JSON)
    # планирование поставок (шаг 5.2): запас после поставки, дней, и сколько дней везти; пусто — 45 и 7
    supply_target_days: Mapped[int | None] = mapped_column(Integer)
    supply_lead_time_days: Mapped[int | None] = mapped_column(Integer)
    supply_safety_days: Mapped[int | None] = mapped_column(Integer)  # страховой запас, дней (10.18); нет — 0
    # период планирования поставок (10.26): спрос — по заказам за столько дней; нет — 30
    supply_demand_days: Mapped[int | None] = mapped_column(Integer)
    # 10.18a: минимум одного товара в поставке на склад, шт. (коробка; пусто — 6) и склад кластера, куда везти, —
    # {ключ кластера: id склада Ozon}; нет кластера — Ozon выберет склад сам
    supply_min_qty: Mapped[int | None] = mapped_column(Integer)
    supply_cluster_warehouses: Mapped[dict | None] = mapped_column(JSON)
    # правка 16.11: рекомендация Ozon — на сколько дней (7 / 14 / 28 / 56, как «Частота поставки» в кабинете); нет — 28
    supply_ozon_days: Mapped[int | None] = mapped_column(Integer)
    # правка 20.11: довозить поставку в кластер до минимума, если запаса хватит не больше чем на столько дней; нет — 60
    supply_topup_days: Mapped[int | None] = mapped_column(Integer)
    # минимальная допустимая прибыль с продажи, ₽ (10.26): в расчёте цены — «цена с минимальной прибылью»; нет — 0
    min_profit_rub: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # порог «низкой маржи», % (шаг 7.1): акции, страница товаров, прибыль по товарам и аномалия «маржа ниже порога»;
    # пусто — 10 % (engine/anomaly_detector.Thresholds)
    low_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # пороги аномалий (шаг 7.1, BUSINESS_LOGIC §7); пусто — по умолчанию. Дни запаса — пороги остатков выше (5.1)
    anomaly_sales_drop_pct: Mapped[int | None] = mapped_column(Integer)  # падение продаж: жёлтая, % (40)
    anomaly_sales_drop_red_pct: Mapped[int | None] = mapped_column(Integer)  # красная, % (70)
    anomaly_sales_growth_pct: Mapped[int | None] = mapped_column(Integer)  # рост продаж, % (200)
    anomaly_price_pct: Mapped[int | None] = mapped_column(Integer)  # изменение цены: жёлтая, % (10)
    anomaly_price_red_pct: Mapped[int | None] = mapped_column(Integer)  # красная, % (30)
    anomaly_commission_pp: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))  # изменение комиссии, п. п. (2)
    anomaly_payout_diff_pct: Mapped[int | None] = mapped_column(Integer)  # выплата разошлась с прогнозом, % (10)
    anomaly_cash_gap_days: Mapped[int | None] = mapped_column(Integer)  # кассовый разрыв: смотрим вперёд, дней (14)
    anomaly_uncategorized_days: Mapped[int | None] = mapped_column(Integer)  # операция без статьи дольше, дней (7)
    # проверки данных (шаг 10.5): данные не обновлялись дольше, часов (24); дней без начислений между загруженными (1)
    anomaly_sync_stale_hours: Mapped[int | None] = mapped_column(Integer)
    anomaly_data_gap_days: Mapped[int | None] = mapped_column(Integer)
    # заявки на скидку (шаг 4.3a): «скоро истекает» — меньше стольких часов до конца заявки (пусто — 24); подсказка
    # «одобрили бы по правилу» — маржа при запрошенной цене не ниже, % (пусто — правило не задано, подсказки нет)
    anomaly_discount_expiry_hours: Mapped[int | None] = mapped_column(Integer)
    discount_rule_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # «Рекомендуемые действия» (шаг 10.6): «Скрыть» — на сколько дней; пусто — 7
    recommendation_hide_days: Mapped[int | None] = mapped_column(Integer)
    # ABC-анализ (шаг 10.10): границы групп, % накопленной доли; пусто — 80 и 95 (engine/abc)
    abc_a_pct: Mapped[int | None] = mapped_column(Integer)
    abc_b_pct: Mapped[int | None] = mapped_column(Integer)
    # «Внешний трафик» (шаг 11.1): префикс для метки UTM_CAMPAIGN из кабинета Ozon (vendor_org_<ID организации>) — свой
    # у каждого магазина; пусто — не задан, конструктор ссылок просит его указать
    traffic_utm_prefix: Mapped[str | None] = mapped_column(String(40))
    # лесенка акций (шаг 9.2, docs/PROMO_LADDER.md): запас якоря над целевой ценой, %, шаг между ступенями, %;
    # защитный подъём цены без скидок — запас над целевой, %, шаг, %, интервал, дней. Пусто — 3, 1, 10, 3, 3
    # (правка 09.12: шаг ступени — от 1 до 3 %, ступень держится 3 дня — ladder_step_max_pct, ladder_hold_days)
    ladder_anchor_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    ladder_step_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    ladder_raise_target_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    ladder_raise_step_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    ladder_raise_every_days: Mapped[int | None] = mapped_column(Integer)
    ladder_step_max_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    ladder_hold_days: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

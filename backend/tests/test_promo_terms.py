"""Условия акций (шаг 9.2a): разбор описания Ozon (HTML → текст, бустинг, бейдж, подборка, главная, счётчик, «Условия
участия»), поля акции и бустинг товара, 2–3 главных факта; синхронизация сохраняет поля, API акций и лесенки их
отдают. Пример описания — окно акции из кабинета Ozon (снимок владельца 02.12.2026)."""
from datetime import datetime, timedelta
from decimal import Decimal as D

from app.engine import promo_terms as pt
from app.engine.promo_ladder import MSK
from tests.test_pricing import auth
from tests.test_promo_ladder import (  # noqa: F401 — фикстура ozon
    A,
    G,
    L,
    get_plan,
    ozon,
    ready,
    sync,
)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=MSK)
DESCRIPTION = (
    "<p><b>Новогодний максимальный бустинг: усиление</b></p>"
    "<p><b>Даты:</b> 7 декабря 2026 г. – 12 января 2027 г.</p>"
    "<p>Специальная акция с максимальным бустингом в поиске и категории для праздничной поры. Скидка выделит ваш "
    "товар — будем показывать его в поиске, каталоге и на странице распродажи.</p>"
    "<p><b>За участие в акции:</b><br>• дадим акционный бустинг в поиске и категории — 55%;<br>"
    "• <b>в период проведения распродажи</b> покажем товары в акционной подборке «Вау-цены», куда покупатели "
    "переходят <b>с главной страницы</b>;<br>• уникальный бейдж «Вау-цены» на карточке товаров <b>во время "
    "распродажи</b>;<br>• покажем счётчик остатков, если остаток акционных товаров будет менее 5&nbsp;000 штук</p>"
    "<p><b>Условия участия</b><br>Добавить и удалить товары можно в любой день акции. Для участия в акции "
    "потребуются индивидуальные скидки для каждого товара.</p>"
)
INFO = pt.PromoInfo(
    title="Новогодний максимальный бустинг: усиление", description=DESCRIPTION,
    start=datetime(2026, 12, 7, tzinfo=MSK), end=datetime(2027, 1, 12, 23, 59, 59, tzinfo=MSK),
    freeze=datetime(2026, 12, 20, tzinfo=MSK), whole_stock=True, banned_products_count=3,
)


def test_clean_html_description():
    text = pt.clean(DESCRIPTION)
    assert "<" not in text and "&nbsp;" not in text
    assert "• дадим акционный бустинг в поиске и категории — 55%;" in text.splitlines()
    assert "менее 5 000 штук" in text
    assert pt.conditions(DESCRIPTION) == (
        "Добавить и удалить товары можно в любой день акции. Для участия в акции потребуются индивидуальные скидки "
        "для каждого товара.")
    assert pt.clean(None) == "" and pt.from_text("") == []


def test_facts_from_description():
    got = {t.key: (t.label, t.source) for t in pt.from_text(DESCRIPTION)}
    assert got == {
        "boost": ("Бустинг до 55 %", "text"),
        "badge": ("Бейдж «Вау-цены»", "text"),
        "collection": ("Подборка «Вау-цены»", "text"),
        "main_page": ("Переходы с главной", "text"),
        "stock_counter": ("Счётчик остатков", "text"),
    }
    # другими словами — пункта нет, текст остаётся (разбор только по словам)
    assert pt.from_text("Покажем товар выше в выдаче") == []
    assert [t.label for t in pt.from_text("Скидка не менее 15% от цены")] == ["Скидка от 15 %"]


def test_all_terms_and_three_highlights():
    items = pt.terms(INFO, NOW)
    keys = [t.key for t in items]
    assert keys[:2] == ["boost", "whole_stock"]
    assert {"badge", "collection", "main_page", "stock_counter", "freeze", "banned", "days"} <= set(keys)
    banned = next(t for t in items if t.key == "banned")
    assert banned.label == "Не пускает: 3 товара" and "кабинете Ozon" in banned.detail
    assert next(t for t in items if t.key == "days").label == "37 дней"  # 07.12 – 12.01, как в кабинете
    top = pt.highlights(items, NOW, INFO.freeze)
    # бустинг, весь остаток, бейдж; подборка — то же «показ», заморозка через 18 дней — не главное
    assert [t.label for t in top] == ["Бустинг до 55 %", "Весь остаток", "Бейдж «Вау-цены»"]
    soon = NOW + timedelta(days=17)  # до заморозки меньше двух суток — важно
    top = pt.highlights(pt.terms(pt.PromoInfo("Акция", None, None, None, INFO.freeze), soon), soon, INFO.freeze)
    assert [t.label for t in top] == ["Заморозка 20.12"]


def test_product_boost_wins_over_text():
    b = pt.Boost(current=D(15), min=D(12), max=D(55), price_min=D(1900), price_max=D(2400))
    items = pt.terms(INFO, NOW, b)
    boosts = [t for t in items if t.key == "boost"]
    assert len(boosts) == 1 and boosts[0].label == "Бустинг 15 % (до 55 %)" and boosts[0].source == "product"
    assert "от 2 400 ₽ до 1 900 ₽" in boosts[0].detail
    assert pt.Boost().known is False


def test_other_fields():
    p = pt.PromoInfo("Акция", None, None, None, NOW - timedelta(days=1), discount_type="PERCENT",
                     discount_value=D(20), is_voucher_action=True, with_targeting=True, order_amount=D(3000))
    got = [t.label for t in pt.terms(p, NOW)]
    assert got == ["Заморожена", "Скидка 20 %", "Нужен промокод", "Часть покупателей", "Заказ от 3 000 ₽"]


async def test_sync_and_api_return_terms(sessions, client, tokens, ozon):  # noqa: F811
    ozon.actions[A].update(description=DESCRIPTION, banned_products_count=2, with_targeting=False)
    ozon.extra[(A, 2001)] = {"current_boost": 15, "min_boost": 12, "max_boost": 55,
                             "price_min_elastic": {"amount": "700"}, "price_max_elastic": {"amount": "790"}}
    env = await ready(sessions, client, tokens, ozon)
    promos = {p["ozon_action_id"]: p for p in (await client.get("/api/v1/promotions", headers=auth(tokens))).json()}
    a = promos[A]
    assert a["banned_products_count"] == 2 and a["description"].startswith("Новогодний максимальный бустинг")
    assert a["conditions"].startswith("Добавить и удалить товары")
    assert [h["label"] for h in a["highlights"]] == ["Бустинг до 55 %", "Бейдж «Вау-цены»", "Не пускает: 2 товара"]
    assert promos[G]["highlights"][0]["label"] == "Весь остаток"  # «Скидка на сток» — весь остаток (§9)
    rows = (await client.get(f"/api/v1/promotions/{env['promo'][A]}/products", headers=auth(tokens))).json()["items"]
    mine = next(r for r in rows if r["product"]["offer_id"] == "LAD-6001")
    assert (D(mine["current_boost"]), D(mine["max_boost"]), D(mine["price_max_elastic"])) == (D(15), D(55), D(790))
    # в лесенке — бустинг этого товара точными цифрами Ozon, а не из текста
    plan = await get_plan(client, tokens, env)
    step = next(s for s in plan["steps"] if s["promotion_id"] == env["promo"][A])
    assert step["highlights"][0] == {"key": "boost", "label": "Бустинг 15 % (до 55 %)", "source": "product",
                                     "detail": "у этого товара, по данным Ozon; больше бустинг — ниже цена: от 790 ₽ "
                                               "до 700 ₽"}
    promo = next(p for p in plan["promos"] if p["promotion_id"] == env["promo"][A])
    assert len(promo["highlights"]) <= 3 and any(t["key"] == "banned" for t in promo["terms"])
    # вторая синхронизация: Ozon убрал бустинг — поля пустые, а не прежние
    ozon.extra[(A, 2001)] = {}
    await sync(sessions, env["user_id"])
    rows = (await client.get(f"/api/v1/promotions/{env['promo'][A]}/products", headers=auth(tokens))).json()["items"]
    assert next(r for r in rows if r["product"]["offer_id"] == "LAD-6001")["current_boost"] is None

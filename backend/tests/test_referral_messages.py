"""Реферальная программа, шаг 11.10: готовые тексты сообщений и напоминания.

Сценарий владельца: добавил участника — сервис уже собрал сообщение с личной ссылкой, «Скопировать и отметить» → ссылка
отправлена; прошла неделя без отчёта «по заказам» — напоминание «пора загрузить»; загрузил — напоминание ушло, а у
участника положен промокод; промокодов нет — красное «участники ждут», создал акцию — «заканчиваются» по порогу; выдал
код — в ответе готовое сообщение, пока не отмечено отправленным — напоминание остаётся; отправил — ушло."""
import json
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import respx
from sqlalchemy import select

from app.core.config import settings
from app.engine import anomaly_detector as det
from app.engine import referral_messages as msg
from app.engine.anomaly_text import describe
from app.models.anomaly import Anomaly
from app.models.notification import NotificationLog, NotificationSettings
from app.services import anomalies
from app.services.sync.finance import today_msk
from tests.test_referral_rewards import (
    add_order,
    detail_row,
    orders_file,
    ready,
    upload,
)
from tests.test_sync_promotions import auth

API = "/api/v1/referral"
TODAY = date(2026, 12, 7)


@pytest.fixture
def ozon():
    with respx.mock(base_url=settings.OZON_API_URL, assert_all_called=False) as mock:
        yield mock


# ── тексты ──


def test_render_defaults_and_missing_values():
    text = msg.render(msg.DEFAULTS[msg.INVITE], {
        "имя": "Анна", "товар": None, "ссылка": "https://www.ozon.ru/product/1/?utm_content=ref_ab2c",
        "скидка": "10 %", "за_сколько": msg.how_many(1)})
    assert text == ("Анна, спасибо за отзыв! Вот ваша личная ссылка — поделитесь ею с друзьями: "
                    "https://www.ozon.ru/product/1/?utm_content=ref_ab2c\n"
                    "За каждую покупку друга по этой ссылке пришлём вам промокод со скидкой 10\u00a0%.")
    # нет товара (ссылка на магазин) — подстановка и пробел перед знаком убираются; неизвестное в скобках — как есть
    assert msg.render("Спасибо за {товар} , {имя} {x}.", {"товар": None, "имя": "Анна"}) == "Спасибо за, Анна {x}."
    assert "FRIEND10A" in msg.preview(msg.REWARD, msg.DEFAULTS[msg.REWARD])


def test_check_templates():
    assert msg.check(msg.INVITE, "  ") is None and msg.check(msg.INVITE, None) is None
    assert msg.check(msg.INVITE, msg.DEFAULTS[msg.INVITE]) is None  # как по умолчанию — не храним копию
    assert msg.check(msg.INVITE, "Привет, {имя}!\r\nСсылка: {ссылка}  ") == "Привет, {имя}!\nСсылка: {ссылка}"
    with pytest.raises(msg.MessageError, match=r"Неизвестная подстановка \{код\}"):
        msg.check(msg.INVITE, "{имя}: {ссылка} {код}")
    with pytest.raises(msg.MessageError, match=r"нужна подстановка \{промокод\}"):
        msg.check(msg.REWARD, "{имя}, спасибо!")
    with pytest.raises(msg.MessageError, match="длиннее"):
        msg.check(msg.INVITE, "{ссылка}" + "а" * msg.MAX_LEN)


def test_how_many_and_reminder_limits():
    assert [msg.how_many(n) for n in (1, 2, 5, 11, 12, 21, 22)] == [
        "каждую покупку друга", "каждые 2 покупки друзей", "каждые 5 покупок друзей", "каждые 11 покупок друзей",
        "каждые 12 покупок друзей", "каждую 21-ю покупку друзей", "каждые 22 покупки друзей"]
    assert msg.check_reminders(7, 0) == (7, 0)
    with pytest.raises(msg.MessageError, match="1–60"):
        msg.check_reminders(0, 5)
    with pytest.raises(msg.MessageError, match="0 — не напоминать"):
        msg.check_reminders(7, 101)


# ── напоминания (движок) ──


def state(**kw) -> det.ReferralState:
    base = {"today": TODAY, "sent": 2, "first_sent": TODAY - timedelta(days=10), "report_end": None, "report_days": 7,
            "awaiting": [], "free_codes": 0, "had_actions": False, "codes_min": 5}
    return det.ReferralState(**{**base, **kw})


def found(s) -> dict[str, list[det.Finding]]:
    return {c.type: c.findings for c in det.referral_reminders(s)}


def test_reminders_engine():
    assert all(c.off for c in det.referral_reminders(None))  # участников нет — проверки не относятся к магазину
    # отчётов нет, ссылка отправлена 10 дней назад — пора; через 7 дней — ещё рано; ссылок не отправляли — не напоминаем
    [rep] = found(state())[det.REFERRAL_REPORT]
    assert (rep.key, rep.severity, rep.metric_after) == (det.SHOP, det.YELLOW, 10)
    assert found(state(first_sent=TODAY - timedelta(days=7)))[det.REFERRAL_REPORT] == []
    assert found(state(sent=0))[det.REFERRAL_REPORT] == []
    assert found(state(report_end=TODAY - timedelta(days=3)))[det.REFERRAL_REPORT] == []
    old = found(state(report_end=TODAY - timedelta(days=9)))[det.REFERRAL_REPORT][0]
    assert describe(det.REFERRAL_REPORT, "yellow", None, old.metric_after, old.threshold, old.details, None, None,
                    TODAY).message.startswith("Последний отчёт — по 28.11.2026, 9 дней назад.")

    anna, ivan = uuid.uuid4(), uuid.uuid4()
    waiting = [det.ReferralAwaiting(anna, "Анна", 1, 3), det.ReferralAwaiting(ivan, "Иван", 0, 1, unsent=1),
               det.ReferralAwaiting(uuid.uuid4(), "Ольга", 0, 0)]
    f = found(state(awaiting=waiting))
    assert [x.key for x in f[det.REFERRAL_REWARD]] == [f"participant:{anna}", f"participant:{ivan}"]
    t = [describe(det.REFERRAL_REWARD, "yellow", None, x.metric_after, None, x.details, None, None, TODAY)
         for x in f[det.REFERRAL_REWARD]]
    assert (t[0].title, t[0].link) == ("Положен промокод: Анна", f"/dashboard/advertising/referral?reward={anna}")
    assert t[0].message.startswith("Друзья выкупили по ссылке участника 3 раза.")
    assert t[1].title == "Промокод не отправлен: Иван"
    [codes] = f[det.REFERRAL_CODES]  # награду ждут, а промокодов нет — красная
    assert codes.severity == det.RED and describe(
        det.REFERRAL_CODES, "red", None, codes.metric_after, codes.threshold, codes.details, None, None,
        TODAY).link == "/dashboard/advertising/referral?tab=codes&new=1"
    assert found(state(awaiting=waiting, free_codes=1))[det.REFERRAL_CODES] == []  # одна награда — один код есть
    [short] = found(state(awaiting=[*waiting, det.ReferralAwaiting(uuid.uuid4(), "Пётр", 2, 2)], free_codes=1))[
        det.REFERRAL_CODES]
    assert short.severity == det.YELLOW and describe(
        det.REFERRAL_CODES, "yellow", None, short.metric_after, short.threshold, short.details, None, None,
        TODAY).title == "Промокодов не хватит: свободно 1, нужно 3"
    assert found(state(awaiting=waiting, free_codes=1, had_actions=True, codes_min=0))[det.REFERRAL_CODES] == []
    low = found(state(free_codes=2, had_actions=True))[det.REFERRAL_CODES]
    assert low[0].severity == det.YELLOW and low[0].details == {"free": 2, "waiting": 0, "min": 5}
    # награду ждут, но кодов на неё хватает — «заканчиваются», а не «не хватит» (найдено в браузере)
    [enough] = found(state(awaiting=waiting, free_codes=2, had_actions=True))[det.REFERRAL_CODES]
    assert describe(det.REFERRAL_CODES, "yellow", None, enough.metric_after, enough.threshold, enough.details, None, None,
                    TODAY).title == "Промокоды заканчиваются: свободно 2"
    assert found(state(free_codes=2, had_actions=False))[det.REFERRAL_CODES] == []  # акций ещё не было — не торопим


# ── сценарий ──


async def active(sessions, store) -> dict[str, Anomaly]:
    async with sessions() as db:
        rows = (await db.scalars(select(Anomaly).where(
            Anomaly.user_id == store, Anomaly.resolved_at.is_(None),
            Anomaly.type.in_((det.REFERRAL_REPORT, det.REFERRAL_REWARD, det.REFERRAL_CODES))))).all()
    return {f"{a.type}:{a.key}": a for a in rows}


async def test_messages_settings_and_participant_text(client, tokens, sessions):
    _, anna = await ready(client, tokens, sessions)
    s = (await client.get(f"{API}/settings", headers=auth(tokens))).json()
    assert s["messages"]["invite"]["is_default"] and s["messages"]["channel"] == "ozon_chat"
    assert [p["key"] for p in s["messages"]["invite"]["placeholders"] if p["required"]] == ["ссылка"]
    assert "Анна" in s["messages"]["invite"]["preview"] and "{" not in s["messages"]["invite"]["preview"]
    assert s["reminders"] == {"report_days": 7, "codes_min": 5, "defaults": True}
    assert anna["message"].startswith("Анна, спасибо за отзыв!") and anna["url"] in anna["message"]
    assert "каждую покупку друга" in anna["message"] and "10\u00a0%" in anna["message"]  # не переносится

    r = await client.put(f"{API}/messages", json={"invite": "{имя}, держите ссылку: {ссылка}", "reward": "",
                                                  "channel": "review"}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    assert not r.json()["messages"]["invite"]["is_default"] and r.json()["messages"]["reward"]["is_default"]
    assert r.json()["messages"]["channel"] == "review"
    p = (await client.get(f"{API}/participants", headers=auth(tokens))).json()["items"][0]
    assert p["message"] == f"Анна, держите ссылку: {anna['url']}"
    bad = await client.put(f"{API}/messages", json={"invite": "{имя}, привет!"}, headers=auth(tokens))
    assert bad.status_code == 400 and "{ссылка}" in bad.json()["detail"]
    bad = await client.put(f"{API}/messages", json={"invite": "{ссылка} {скидкa}"}, headers=auth(tokens))
    assert bad.status_code == 400 and "Неизвестная подстановка" in bad.json()["detail"]
    await client.put(f"{API}/messages", json={"invite": None}, headers=auth(tokens))  # снова по умолчанию
    assert (await client.get(f"{API}/settings", headers=auth(tokens))).json()["messages"]["invite"]["is_default"]

    r = await client.put(f"{API}/reminders", json={"report_days": 61, "codes_min": 5}, headers=auth(tokens))
    assert r.status_code == 400 and "1–60" in r.json()["detail"]
    r = await client.put(f"{API}/reminders", json={"report_days": 14, "codes_min": 0}, headers=auth(tokens))
    assert r.json()["reminders"] == {"report_days": 14, "codes_min": 0, "defaults": False}

    # быстрые вкладки 11.9 «Друзья купили» и «Ждут награды» — API их принимает
    for tab in ("bought", "reward"):
        assert (await client.get(f"{API}/participants", params={"tab": tab}, headers=auth(tokens))).status_code == 200
        assert (await client.get(f"{API}/participants/export", params={"tab": tab},
                                 headers=auth(tokens))).status_code == 200
    titles = [e["title"] for e in (await client.get("/api/v1/analytics/events", headers=auth(tokens))).json()["items"]]
    assert "Изменены тексты сообщений реферальной программы" in titles
    assert "Изменены напоминания реферальной программы" in titles


async def test_reminders_scenario(client, tokens, sessions, ozon, monkeypatch):
    store, anna = await ready(client, tokens, sessions)
    today = today_msk()
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "123456:TEST")  # Telegram подключён — напоминания и туда
    async with sessions() as db:
        db.add(NotificationSettings(user_id=store, chat_id=777, linked_at=datetime.now(UTC)))
        await db.commit()
    async with sessions() as db:
        await anomalies.detect(db, store, only=("referral",))
    assert await active(sessions, store) == {}  # ссылку ещё не отправили — напоминать не о чем

    # отправили 10 дней назад, отчётов нет — пора загрузить
    r = await client.post(f"{API}/participants/{anna['id']}/sent",
                          json={"channel": "ozon_chat", "sent_on": str(today - timedelta(days=10))}, headers=auth(tokens))
    assert r.status_code == 200
    assert set(await active(sessions, store)) == {"referral_report:shop"}
    alerts = (await client.get("/api/v1/anomalies", params={"section": "referral"}, headers=auth(tokens))).json()
    assert alerts["items"][0]["title"] == "Пора загрузить отчёт Ozon «по заказам»"
    assert alerts["items"][0]["link"] == "/dashboard/advertising/referral?tab=purchases"
    assert "Продвижение → Внешний трафик → Отчёты" in alerts["items"][0]["message"]

    # загрузили свежий отчёт: друг купил — отчёт больше не нужен, положен промокод, а промокодов нет
    sku, day = 900001001, today - timedelta(days=5)
    await add_order(sessions, store, "11114821-0137", sku, day, "delivered", revenue=True)
    name = f"vendor_1_campaigns_orders_{today - timedelta(days=30):%d.%m.%Y}-{today - timedelta(days=1):%d.%m.%Y}.xlsx"
    r = await upload(client, tokens, orders_file([detail_row(str(day), sku, f"ref_{anna['code']}", "****4821-0137")]),
                     name)
    assert r.status_code == 201, r.text
    got = await active(sessions, store)
    assert set(got) == {f"referral_reward:participant:{anna['id']}", "referral_codes:codes:none"}
    assert got["referral_codes:codes:none"].severity == "red"
    # созданные действием — сразу в очереди Telegram (часовая проверка их новыми уже не посчитает)
    async with sessions() as db:
        queued = set((await db.scalars(select(NotificationLog.anomaly_id).where(
            NotificationLog.user_id == store, NotificationLog.status == "pending"))).all())
    assert {a.id for a in got.values()} <= queued

    # создали акцию с двумя кодами: красное ушло, но кодов меньше порога 5 — жёлтое «заканчиваются»
    pv = (await client.post(f"{API}/actions/preview", json={"discount_type": "percent", "discount_value": "10",
                                                            "count_codes": 2}, headers=auth(tokens))).json()
    ozon.post("/v1/seller-actions/create/voucher").respond(200, json={"action_id": 778})
    ozon.post("/v1/seller-actions/products/add").respond(200, json={})
    ozon.post("/v1/seller-actions/voucher/get").respond(200, json={"file": "https://cdn1.ozone.ru/codes/778.csv"})
    with respx.mock(assert_all_called=False) as files:
        files.get("https://cdn1.ozone.ru/codes/778.csv").respond(
            200, content="Промокод;Статус\nAAA111;new\nBBB222;new\n".encode("utf-8-sig"))
        files.route(host="ozon.test").pass_through()
        r = await client.post(f"{API}/actions/{pv['id']}/apply", json={"confirmed": True}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    got = await active(sessions, store)
    assert "referral_codes:codes:none" not in got and got["referral_codes:codes:low"].severity == "yellow"
    assert json.loads(json.dumps(got["referral_codes:codes:low"].details)) == {"free": 2, "waiting": 1, "min": 5}
    r = await client.put(f"{API}/reminders", json={"report_days": 7, "codes_min": 0}, headers=auth(tokens))
    assert "referral_codes:codes:low" not in await active(sessions, store)  # порог 0 — не напоминать

    # выдали код — в ответе готовое сообщение; пока не отправлен — напоминание остаётся
    r = await client.post(f"{API}/participants/{anna['id']}/reward", headers=auth(tokens))
    assert r.status_code == 200, r.text
    code = r.json()
    assert code["code"] == "AAA111" and code["message"].startswith("Анна, ваши друзья купили по вашей ссылке")
    assert "AAA111" in code["message"] and "10\u00a0%" in code["message"]
    got = await active(sessions, store)
    assert got[f"referral_reward:participant:{anna['id']}"].details["unsent"] == 1
    r = await client.post(f"{API}/rewards/{code['id']}/sent", json={"channel": "ozon_chat"}, headers=auth(tokens))
    assert r.status_code == 204
    assert await active(sessions, store) == {}

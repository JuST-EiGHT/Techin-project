"""`./scripts/admin.sh telegram-check` (правка 07.12.2026): почему не приходят уведомления в Telegram — по шагам,
с понятным «что сделать»; токен не показывается ни в одном случае. Telegram — respx, как в test_notifications."""
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from app import admin
from app.core.config import settings
from app.models.notification import (
    FAILED,
    PENDING,
    NotificationLog,
    NotificationSettings,
)
from app.models.user import User
from tests.conftest import USER

TOKEN = "123456:TEST-token-never-shown-1234567890ab"
API = f"https://api.telegram.org/bot{TOKEN}"
ME = {"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "Ozon Analytics", "username": "ozon_test_bot"}}
NO_HOOK = {"ok": True, "result": {"url": "", "has_custom_certificate": False, "pending_update_count": 0}}
CHAT = 424242


async def check(sessions, *argv) -> tuple[int, str]:
    lines: list[str] = []
    code = await admin.run(["telegram-check", *argv], sessions, out=lines.append, ask=lambda _p: "")
    text = "\n".join(lines)
    assert TOKEN not in text
    return code, text


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "TELEGRAM_BOT_USERNAME", "@ozon_test_bot")
    monkeypatch.setattr(settings, "TELEGRAM_API_URL", "")
    monkeypatch.setattr(settings, "SITE_URL", "https://app.example")
    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.telegram.org/").respond(302)
        router.post(f"{API}/getMe").respond(json=ME)
        router.post(f"{API}/getWebhookInfo").respond(json=NO_HOOK)
        router.post(f"{API}/sendMessage").respond(json={"ok": True, "result": {
            "message_id": 1, "date": 1_790_000_000, "chat": {"id": CHAT, "type": "private"}, "text": "x"}})
        yield router


async def link(sessions, **extra) -> User:
    async with sessions() as db:
        user = await db.scalar(select(User).where(User.email == USER["email"].lower()))
        db.add(NotificationSettings(user_id=user.id, chat_id=CHAT, linked_at=datetime.now(UTC), **extra))
        await db.commit()
    return user


async def test_no_token(sessions, monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "")
    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.telegram.org/").respond(302)
        code, text = await check(sessions)
    assert code == 0
    assert "TELEGRAM_BOT_TOKEN: не задан" in text and "не проверить: нет токена" in text
    assert "1. Впишите TELEGRAM_BOT_TOKEN" in text


async def test_telegram_unreachable(sessions, monkeypatch):
    """Главная причина 11.2026: сервер не достаёт до api.telegram.org — так и написано, с выходом."""
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "TELEGRAM_API_URL", "")
    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.telegram.org/").mock(side_effect=httpx.ConnectTimeout("timed out"))
        me = router.post(f"{API}/getMe")
        code, text = await check(sessions)
    assert code == 0 and not me.called
    assert "api.telegram.org: не отвечает за 10 с (ConnectTimeout)" in text
    assert "Сервер не достаёт до Telegram" in text and "TELEGRAM_API_URL" in text


async def test_all_good_and_test_message(client, tokens, sessions, bot):
    user = await link(sessions)
    code, text = await check(sessions, USER["email"], "--send")
    assert code == 0
    assert "Telegram принял токен: бот @ozon_test_bot" in text
    assert "Непрочитанных сообщений нет" in text
    assert f"{user.email}: подключён" in text
    assert "тестовое сообщение отправлено" in text and "Всё в порядке" in text
    assert bot.routes[3].called  # sendMessage


async def test_invalid_token(sessions, bot):
    bot.post(f"{API}/getMe").respond(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})
    _, text = await check(sessions)
    assert "Telegram не принял токен" in text and "@BotFather" in text


async def test_bot_not_reading_and_wrong_username(sessions, bot, monkeypatch):
    """Боту пишут, а сервис bot не читает (не запущен) — и имя в настройках не от этого токена."""
    monkeypatch.setattr(settings, "TELEGRAM_BOT_USERNAME", "other_bot")
    bot.post(f"{API}/getWebhookInfo").respond(json={"ok": True, "result": {
        "url": "", "has_custom_certificate": False, "pending_update_count": 3}})
    _, text = await check(sessions)
    assert "Непрочитанных ботом сообщений: 3" in text and "./scripts/compose.sh logs --tail 50 bot" in text
    assert "Впишите TELEGRAM_BOT_USERNAME=ozon_test_bot" in text


async def test_webhook_elsewhere(sessions, bot):
    bot.post(f"{API}/getWebhookInfo").respond(json={"ok": True, "result": {
        "url": "https://elsewhere.example/hook", "has_custom_certificate": False, "pending_update_count": 0,
        "last_error_message": "Connection refused"}})
    _, text = await check(sessions)
    assert "У бота задан webhook" in text and "elsewhere.example" not in text
    assert "Токен бота подключён ещё где-то" in text


async def test_chat_not_linked(client, tokens, sessions, bot):
    _, text = await check(sessions, USER["email"])
    assert "ни один аккаунт не подключил Telegram" in text and "«Подключить Telegram»" in text


async def test_blocked_chat_and_stuck_queue(client, tokens, sessions, bot):
    """Бот остановлен в Telegram; уведомления стоят в очереди и не уходят; последняя ошибка — без токена."""
    user = await link(sessions, blocked_at=datetime.now(UTC))
    now = datetime.now(UTC)
    async with sessions() as db:
        db.add(NotificationLog(user_id=user.id, kind="anomaly", status=PENDING, created_at=now, send_after=now))
        db.add(NotificationLog(user_id=user.id, kind="test", status=FAILED, chat_id=CHAT, created_at=now - timedelta(hours=1),
                               send_after=now, error=f"Forbidden: bot was blocked by the user ({TOKEN})"))
        db.add(NotificationLog(user_id=user.id, kind="test", status=FAILED, chat_id=CHAT,
                               created_at=now - timedelta(days=30), send_after=now, error="старое"))
        await db.commit()
    _, text = await check(sessions, USER["email"])
    assert "бот заблокирован или остановлен в Telegram" in text and "нажмите «Запустить»" in text
    assert "за 7 дней: отправлено 0, не отправлено 1, ждут отправки 1" in text
    assert "последняя ошибка отправки: Forbidden: bot was blocked by the user" in text
    assert "запущены worker и beat" in text


async def test_unknown_email(sessions, bot):
    code, text = await check(sessions, "nobody@example.com")
    assert code == 1 and "не найден" in text

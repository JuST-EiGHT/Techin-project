"""Вход и сеансы по жалобам владельца (TEH-219 и ещё две, 02.12.2026): два устройства, смена пароля, обновление токена
из двух окон и после потерянного ответа. Браузерная часть (cookies, «закрыли браузер», 502) — сценарий Playwright,
`docs/DONE.md`."""
import asyncio
import uuid
from datetime import timedelta

from sqlalchemy import select

from app.models.user import User
from app.models.user_session import UserSession
from app.services import account
from app.services.security import decode_token
from app.services.token_blacklist import blacklist
from tests.conftest import USER

URL = "/api/v1/auth"
NEW_PASSWORD = "newpassword456"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7_2 like Mac OS X) AppleWebKit/605.1.15 GSA/372.0 Mobile/15E148"
DESKTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/157.0.0.0 Safari/537.36 Edg/157.0.0.0"


def auth(t: dict) -> dict:
    return {"Authorization": f"Bearer {t['access_token']}"}


async def login(client, agent: str, ip: str, password: str = USER["password"]):
    return await client.post(f"{URL}/login", json={"email": USER["email"], "password": password},
                              headers={"User-Agent": agent, "X-Forwarded-For": ip})


async def refresh(client, t: dict):
    return await client.post(f"{URL}/refresh", json={"refresh_token": t["refresh_token"]})


async def me(client, t: dict) -> int:
    return (await client.get(f"{URL}/me", headers=auth(t))).status_code


async def test_login_on_phone_keeps_computer_signed_in(client, tokens):
    """Жалоба 1: вход с другого устройства не завершает сеанс этого — ни сразу, ни при обновлении токенов."""
    computer = (await login(client, DESKTOP, "203.0.113.10")).json()
    phone = (await login(client, PHONE, "198.51.100.20")).json()
    assert decode_token(computer["access_token"])["sid"] != decode_token(phone["access_token"])["sid"]
    assert await me(client, computer) == 200 and await me(client, phone) == 200
    # оба обновляют токены — каждый своим сеансом
    computer, phone = (await refresh(client, computer)).json(), (await refresh(client, phone)).json()
    assert await me(client, computer) == 200 and await me(client, phone) == 200
    # выход на телефоне — только телефон
    await client.post(f"{URL}/logout", json={"refresh_token": phone["refresh_token"]}, headers=auth(phone))
    assert await me(client, computer) == 200 and (await refresh(client, computer)).status_code == 200
    assert (await refresh(client, phone)).status_code == 401


async def test_two_windows_refresh_at_once(client, tokens):
    """Два окна (или два процесса uvicorn) обновляют токен одним refresh одновременно — обе пары рабочие, а refresh,
    оставшийся в cookie, обновляется и дальше, в том числе после окна в 60 с."""
    first, second = await asyncio.gather(refresh(client, tokens), refresh(client, tokens))
    assert first.status_code == 200 and second.status_code == 200
    blacklist._rotated.clear()  # прошло больше минуты
    for pair in (first.json(), second.json(), tokens):
        assert await me(client, (await refresh(client, pair)).json()) == 200


async def test_lost_refresh_answer_then_reopen(client, tokens):
    """Жалоба 3 (TEH-219): обновление началось, сайт закрыли — сервер выдал пару, браузер её не получил. Через сутки
    сайт открыли: доступ истёк, в cookie — прежний refresh. Вход держится."""
    assert (await refresh(client, tokens)).status_code == 200  # ответ потерян
    blacklist._rotated.clear()
    again = await refresh(client, tokens)
    assert again.status_code == 200 and await me(client, again.json()) == 200


async def test_ended_or_expired_session_needs_login(client, tokens, sessions):
    """Отнять доступ можно: завершённый сеанс не обновляется ни новым, ни прежним refresh; сеанс без активности дольше
    срока refresh — тоже."""
    newer = (await refresh(client, tokens)).json()
    sid = decode_token(tokens["access_token"])["sid"]
    other = (await login(client, PHONE, "198.51.100.20")).json()
    assert (await client.delete(f"{URL}/sessions/{sid}", headers=auth(other))).status_code == 204
    assert (await refresh(client, tokens)).status_code == 401 and (await refresh(client, newer)).status_code == 401

    async with sessions() as db:
        s = await db.get(UserSession, uuid.UUID(decode_token(other["access_token"])["sid"]))
        s.last_seen_at = account.utcnow() - timedelta(days=31)
        await db.commit()
    assert (await refresh(client, other)).status_code == 401


async def test_password_change_then_new_password_everywhere(client, tokens, sessions):
    """Жалоба 2: сменили пароль на компьютере — на всех устройствах вход заново (так задумано), и новый пароль
    подходит везде: хэш меняется у аккаунта (не у магазина), вход идёт по нему, кэша хэша нет."""
    uid = uuid.UUID(decode_token(tokens["access_token"])["sub"])
    async with sessions() as db:  # второй магазин аккаунта (шаг 8.4b) — строка users без email и пароля
        db.add(User(owner_id=uid, store_name="Второй", is_active=True))
        await db.commit()
    computer = (await login(client, DESKTOP, "203.0.113.10")).json()
    phone = (await login(client, PHONE, "198.51.100.20")).json()

    r = await client.post(f"{URL}/change-password", json={"current_password": USER["password"],
                                                         "new_password": NEW_PASSWORD}, headers=auth(computer))
    assert r.status_code == 204
    for t in (computer, phone):
        assert await me(client, t) == 401 and (await refresh(client, t)).status_code == 401
    assert (await login(client, PHONE, "198.51.100.20")).status_code == 401  # старый пароль
    assert (await login(client, PHONE, "198.51.100.20", NEW_PASSWORD)).status_code == 200
    assert (await login(client, DESKTOP, "203.0.113.10", NEW_PASSWORD)).status_code == 200
    async with sessions() as db:
        store = await db.scalar(select(User).where(User.owner_id == uid))
    assert store.hashed_password is None and store.email is None


async def test_old_password_attempts_do_not_block_new_one(client, tokens):
    """Телефон пять раз подставил старый пароль — вход заблокирован. Смена пароля снимает блокировку: новый пароль
    сразу проходит, а не «Слишком много неудачных попыток»."""
    computer = (await login(client, DESKTOP, "203.0.113.10")).json()
    for _ in range(5):
        assert (await login(client, PHONE, "198.51.100.20", "old-saved-password")).status_code == 401
    assert (await login(client, PHONE, "198.51.100.20")).status_code == 429
    await client.post(f"{URL}/change-password", json={"current_password": USER["password"],
                                                      "new_password": NEW_PASSWORD}, headers=auth(computer))
    assert (await login(client, PHONE, "198.51.100.20", NEW_PASSWORD)).status_code == 200

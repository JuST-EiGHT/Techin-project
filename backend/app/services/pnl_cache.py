"""Кэш P&L на 5 минут (шаг 3.2): ключ — пользователь + параметры запроса.

Сброс — по версии пользователя: загрузка отчёта, правка себестоимости или налогового профиля,
синхронизация начислений увеличивают версию, и старые ключи больше не читаются (истекают сами).
Redis — общий для API и воркеров Celery; без Redis (тесты, локальный запуск) — память процесса.
Клиент Redis привязан к циклу событий: у задач Celery цикл свой на каждый запуск.
"""
import asyncio
import hashlib
import json
import logging
import time
import uuid

from app.core.config import settings

log = logging.getLogger(__name__)
TTL = 300
DAY_TTL = 26 * 3600  # итоги «на сутки» (daily): ключ с датой, запас на смену дня
_RETRY_AFTER = 60  # Redis недоступен — следующую попытку подключения не раньше чем через минуту


class PnLCache:
    def __init__(self) -> None:
        self._client = None
        self._loop = None
        self._failed_at: float | None = None
        self._memory: dict[str, tuple[float, str]] = {}
        self._versions: dict[str, int] = {}
        self._objects: dict[tuple[uuid.UUID, str], tuple[float, int, object]] = {}

    async def _redis(self):
        loop = asyncio.get_running_loop()
        if self._client is not None and self._loop is loop:
            return self._client
        if self._failed_at is not None and time.monotonic() - self._failed_at < _RETRY_AFTER:
            return None
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=1)
            await client.ping()
            self._client, self._loop, self._failed_at = client, loop, None
            return client
        except Exception:  # noqa: BLE001
            self._client, self._failed_at = None, time.monotonic()
            log.warning("Redis недоступен — кэш P&L хранится в памяти процесса")
            return None

    async def _version(self, user_id: uuid.UUID) -> int:
        key = f"pnl:ver:{user_id}"
        r = await self._redis()
        if r is not None:
            return int(await r.get(key) or 0)
        return self._versions.get(key, 0)

    async def _key(self, user_id: uuid.UUID, kind: str, params: dict) -> str:
        digest = hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()
        return f"pnl:{user_id}:{await self._version(user_id)}:{kind}:{digest}"

    async def aclose(self) -> None:
        """Закрыть клиент Redis в его же цикле событий. Задачи Celery вызывают в конце каждого запуска (у каждого свой
        asyncio.run): брошенный клиент закрывался бы сборщиком мусора уже без цикла — «Event loop is closed» в журнале."""
        client, loop = self._client, self._loop
        self._client = self._loop = None
        if client is not None and loop is asyncio.get_running_loop():
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001 — закрытие соединения не должно ронять задачу
                pass

    async def get(self, user_id: uuid.UUID, kind: str, params: dict) -> dict | None:
        key = await self._key(user_id, kind, params)
        r = await self._redis()
        if r is not None:
            raw = await r.get(key)
            return json.loads(raw) if raw else None
        hit = self._memory.get(key)
        if hit is None or hit[0] < time.monotonic():
            self._memory.pop(key, None)
            return None
        return json.loads(hit[1])

    async def set(self, user_id: uuid.UUID, kind: str, params: dict, value: dict) -> None:
        key = await self._key(user_id, kind, params)
        raw = json.dumps(value, default=str)
        r = await self._redis()
        if r is not None:
            await r.set(key, raw, ex=TTL)
        else:
            self._memory[key] = (time.monotonic() + TTL, raw)

    async def invalidate(self, user_id: uuid.UUID) -> None:
        key = f"pnl:ver:{user_id}"
        r = await self._redis()
        if r is not None:
            await r.incr(key)
        else:
            self._versions[key] = self._versions.get(key, 0) + 1
            prefix = f"pnl:{user_id}:"
            for k in [k for k in self._memory if k.startswith(prefix)]:
                del self._memory[k]
        for k in [k for k in self._objects if k[0] == user_id]:
            del self._objects[k]

    async def object(self, user_id: uuid.UUID, kind: str, ttl: float, factory):
        """Готовый расчёт магазина как объект Python (не JSON) в памяти процесса на ttl секунд — для тяжёлых расчётов,
        которые нужны сразу нескольким страницам (рекомендации, отчёт поставок: главная, страница каждого товара;
        жалоба 18.11.2026 — страница товара ~6 с на слабом сервере). Сбрасывается вместе с кэшем P&L (invalidate:
        начисления, отчёты, себестоимость, налоги, успешная синхронизация). Результат не изменять — он общий."""
        version = await self._version(user_id)
        hit = self._objects.get((user_id, kind))
        if hit is not None and hit[0] > time.monotonic() and hit[1] == version:
            return hit[2]
        value = await factory()
        self._objects[(user_id, kind)] = (time.monotonic() + ttl, version, value)
        return value

    async def daily(self, user_id: uuid.UUID, kind: str, day, factory) -> dict:
        """Медленно меняющийся итог магазина (доли выкупа и возвратов за год) — на сутки: ключ — день, синхронизации его
        не сбрасывают (за год доля от одной новой продажи почти не меняется, а пересчёт года после каждой
        синхронизации нагружал бы сервер — правка 18.12.2026). factory — корутина, результат — dict для JSON."""
        key = f"pnl:day:{user_id}:{kind}:{day}"
        r = await self._redis()
        if r is not None:
            raw = await r.get(key)
            if raw:
                return json.loads(raw)
        else:
            hit = self._memory.get(key)
            if hit is not None and hit[0] > time.monotonic():
                return json.loads(hit[1])
        value = await factory()
        raw = json.dumps(value, default=str)
        if r is not None:
            await r.set(key, raw, ex=DAY_TTL)
        else:
            self._memory[key] = (time.monotonic() + DAY_TTL, raw)
        return value

    def clear_memory(self) -> None:
        """Для тестов: пустой кэш в памяти."""
        self._memory.clear()
        self._versions.clear()
        self._objects.clear()


cache = PnLCache()

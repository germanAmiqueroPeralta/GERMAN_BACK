"""Limites de intentos de login por IP y bloqueo de usuarios inexistentes.

Con REDIS_URL los contadores viven en Redis y valen para TODOS los servidores y procesos (si no, con N
servidores el limite real seria N veces el configurado). Sin Redis, o si falla, se usa la memoria del
proceso como antes. Los bloqueos de usuarios que SI existen estan en PostgreSQL (users.locked_until).
"""

import hashlib
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from ....core.cache import shared_cache
from ....core.config.config import config

_attempts: dict[str, deque[float]] = defaultdict(deque)
WINDOW_SECONDS = 60


def _local_allow(key: str) -> bool:
    now = time.monotonic()
    bucket = _attempts[key]
    while bucket and now - bucket[0] > WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= config.login_rate_limit:
        return False
    bucket.append(now)
    if len(_attempts) > 10000:
        for stale in [k for k, v in _attempts.items() if not v or now - v[-1] > WINDOW_SECONDS]:
            _attempts.pop(stale, None)
    return True


async def allow_login_attempt(ip: str | None) -> bool:
    key = ip or "unknown"
    if shared_cache.available():
        try:
            return await shared_cache.incr(f"login:ip:{key}", WINDOW_SECONDS) <= config.login_rate_limit
        except shared_cache.RedisUnavailable:
            pass
    return _local_allow(key)


_unknown_logins: dict[str, list] = {}
MAX_TRACKED_LOGINS = 10000


def _login_key(login: str) -> str:
    return login.strip().lower()


def _redis_login_key(login: str) -> str:
    # Hash: en Redis no quedan nombres de usuario escritos (pueden ser DNI o correos mal tipeados).
    return hashlib.sha256(_login_key(login).encode()).hexdigest()[:32]


def _prune_unknown(now: datetime) -> None:
    if len(_unknown_logins) <= MAX_TRACKED_LOGINS:
        return
    for key in [k for k, (_, until, seen) in _unknown_logins.items() if (until is None or until <= now) and now - seen > timedelta(minutes=config.login_lock_minutes)]:
        _unknown_logins.pop(key, None)
    while len(_unknown_logins) > MAX_TRACKED_LOGINS:
        _unknown_logins.pop(next(iter(_unknown_logins)))


def _local_locked_until(login: str) -> datetime | None:
    entry = _unknown_logins.get(_login_key(login))
    if entry is None or entry[1] is None:
        return None
    if entry[1] <= datetime.now(timezone.utc):
        _unknown_logins.pop(_login_key(login), None)
        return None
    return entry[1]


def _local_register_failure(login: str) -> datetime | None:
    now = datetime.now(timezone.utc)
    key = _login_key(login)
    attempts, _, _ = _unknown_logins.get(key, [0, None, now])
    attempts += 1
    locked_until = now + timedelta(minutes=config.login_lock_minutes) if attempts >= config.login_max_attempts else None
    _unknown_logins[key] = [0 if locked_until else attempts, locked_until, now]
    _prune_unknown(now)
    return locked_until


async def unknown_login_locked_until(login: str) -> datetime | None:
    if shared_cache.available():
        try:
            until = await shared_cache.get_json(f"login:unk-lock:{_redis_login_key(login)}")
            if until is None:
                return None
            locked = datetime.fromtimestamp(float(until), timezone.utc)
            return locked if locked > datetime.now(timezone.utc) else None
        except shared_cache.RedisUnavailable:
            pass
    return _local_locked_until(login)


async def register_unknown_login_failure(login: str) -> datetime | None:
    if shared_cache.available():
        try:
            key = _redis_login_key(login)
            lock_seconds = config.login_lock_minutes * 60
            # Los fallos se cuentan en una ventana del mismo largo que el bloqueo (como la memoria local,
            # que olvida los intentos viejos al podar).
            if await shared_cache.incr(f"login:unk-count:{key}", lock_seconds) < config.login_max_attempts:
                return None
            locked_until = datetime.now(timezone.utc) + timedelta(seconds=lock_seconds)
            await shared_cache.set_json(f"login:unk-lock:{key}", locked_until.timestamp(), lock_seconds)
            await shared_cache.delete(f"login:unk-count:{key}")
            return locked_until
        except shared_cache.RedisUnavailable:
            pass
    return _local_register_failure(login)

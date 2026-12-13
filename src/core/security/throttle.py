import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from ..cache import shared_cache
from ..logger.logger import logger

# Con REDIS_URL el limite se cuenta en Redis (vale para todos los servidores); sin Redis, o si falla, en
# la memoria del proceso.
_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
MAX_TRACKED = 10000


def _local_allow(key: tuple[str, str], limit: int, window_seconds: int) -> bool:
    now = time.monotonic()
    bucket = _hits[key]
    while bucket and now - bucket[0] > window_seconds:
        bucket.popleft()
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    if len(_hits) > MAX_TRACKED:
        for stale in [k for k, v in _hits.items() if not v or now - v[-1] > 3600]:
            _hits.pop(stale, None)
    return True


async def _allow(action: str, user_id: str, limit: int, window_seconds: int) -> bool:
    if shared_cache.available():
        try:
            return await shared_cache.incr(f"throttle:{action}:{user_id}", window_seconds) <= limit
        except shared_cache.RedisUnavailable:
            pass
    return _local_allow((action, user_id), limit, window_seconds)


def throttle(action: str, limit: int, window_seconds: int):
    async def dependency(request: Request) -> None:
        user = getattr(request.state, "user", None)
        if user is None:
            raise HTTPException(status_code=401, detail="No autenticado")
        if not await _allow(action, str(user["sub"]), limit, window_seconds):
            logger.warning(f"429 limite de {action} alcanzado por el usuario {user['sub']}")
            raise HTTPException(
                status_code=429,
                detail=f"Demasiadas solicitudes de este tipo, espera {max(1, window_seconds // 60)} minuto(s) e intenta de nuevo",
            )

    return dependency

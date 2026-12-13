"""Estado compartido entre servidores en Redis (ElastiCache en AWS).

Con varios servidores detras del ALB, lo que vive en la memoria de un proceso no lo ven los demas:
cache de lecturas (permisos, consultas pesadas a HIS) y contadores de intentos (login, throttle).
Este modulo los pone en Redis. Sin REDIS_URL no hace nada y cada modulo sigue usando su memoria local
(desarrollo, pruebas, un solo servidor).

Si Redis falla, cada llamada lanza RedisUnavailable y el llamador vuelve a su memoria local; durante
BACKOFF_SECONDS no se reintenta (una peticion nunca espera a un Redis caido mas de un timeout).
"""

import json
import time
from typing import Any, Awaitable, Callable

from ..config.config import config
from ..logger.logger import logger

PREFIX = "sicna:"
BACKOFF_SECONDS = 30
_client = None
_down_until = 0.0


class RedisUnavailable(Exception):
    pass


def available() -> bool:
    return bool(config.redis_url) and time.monotonic() >= _down_until


def _redis():
    global _client
    if _client is None:
        import redis.asyncio as redis  # solo se carga si hay REDIS_URL

        _client = redis.from_url(
            config.redis_url,
            decode_responses=True,
            socket_timeout=1.0,
            socket_connect_timeout=1.0,
            health_check_interval=30,
            max_connections=50,
        )
    return _client


def _failed(err: Exception) -> RedisUnavailable:
    global _down_until
    if time.monotonic() >= _down_until:
        logger.warning(f"Redis no disponible, se usa la memoria local {BACKOFF_SECONDS} s: {type(err).__name__}: {err}")
    _down_until = time.monotonic() + BACKOFF_SECONDS
    return RedisUnavailable(str(err))


def _check() -> None:
    if not available():
        raise RedisUnavailable("Redis no configurado o en espera tras un fallo")


async def get_json(key: str) -> Any | None:
    """Valor guardado con set_json, o None si no esta (o vencio)."""
    _check()
    try:
        raw = await _redis().get(PREFIX + key)
    except Exception as err:
        raise _failed(err) from err
    return None if raw is None else json.loads(raw)


async def set_json(key: str, value: Any, ttl_seconds: int) -> None:
    _check()
    try:
        await _redis().set(PREFIX + key, json.dumps(value, separators=(",", ":")), ex=max(1, int(ttl_seconds)))
    except Exception as err:
        raise _failed(err) from err


async def read_through(key: str, ttl_seconds: int, loader: Callable[[], Awaitable[Any]]) -> Any:
    """Cache de lectura compartido: devuelve el valor de Redis o lo calcula con loader() y lo guarda.
    Lanza RedisUnavailable solo ANTES de llamar a loader (el llamador usa entonces su cache local); si
    falla al guardar, devuelve igual el valor calculado. El valor debe ser serializable a JSON y no None."""
    cached = await get_json(key)
    if cached is not None:
        return cached
    value = await loader()
    try:
        await set_json(key, value, ttl_seconds)
    except RedisUnavailable:
        pass
    return value


async def delete(*keys: str) -> None:
    if not keys:
        return
    _check()
    try:
        await _redis().delete(*(PREFIX + k for k in keys))
    except Exception as err:
        raise _failed(err) from err


async def incr(key: str, window_seconds: int) -> int:
    """Suma 1 al contador y lo devuelve. El contador vence window_seconds despues del PRIMER incremento
    (ventana fija), asi todos los servidores cuentan en la misma ventana."""
    _check()
    try:
        pipe = _redis().pipeline(transaction=True)
        pipe.incr(PREFIX + key)
        pipe.expire(PREFIX + key, max(1, int(window_seconds)), nx=True)
        count, _ = await pipe.execute()
    except Exception as err:
        raise _failed(err) from err
    return int(count)


async def bump_generation(name: str) -> None:
    """Invalida de una vez todas las entradas de un grupo (ver generation)."""
    _check()
    try:
        await _redis().incr(PREFIX + "gen:" + name)
    except Exception as err:
        raise _failed(err) from err


async def generation(name: str) -> str:
    """Numero de generacion de un grupo de claves: va dentro de la clave de cada entrada, asi que
    bump_generation deja inaccesibles todas las anteriores (vencen solas por su TTL)."""
    _check()
    try:
        return await _redis().get(PREFIX + "gen:" + name) or "0"
    except Exception as err:
        raise _failed(err) from err


async def close() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception:
            pass
        _client = None


async def ping() -> bool:
    if not config.redis_url:
        return False
    try:
        return bool(await _redis().ping())
    except Exception as err:
        _failed(err)
        return False

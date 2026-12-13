import time
from uuid import UUID

from ....core.cache import shared_cache
from ..repositories.permission_repositories import permissionRepository

# Cache de los permisos de cada usuario: evita una consulta con 4 JOIN en cada peticion.
# Con REDIS_URL vive en Redis y la comparten todos los servidores y procesos: al crear, editar o borrar
# roles, permisos o usuarios se invalida para todos a la vez. Sin Redis (o si Redis falla) se usa la
# memoria del proceso: los demas procesos ven el cambio como maximo CACHE_SECONDS despues.
# Bloquear o desactivar un usuario revoca sus sesiones, y la sesion se valida en cada peticion: eso
# sigue siendo inmediato.
CACHE_SECONDS = 30
MAX_CACHED_USERS = 10000
_GROUP = "perm"
_cache: dict[UUID, tuple[float, frozenset[str]]] = {}


async def invalidate_permission_cache() -> None:
    _cache.clear()
    if shared_cache.available():
        try:
            await shared_cache.bump_generation(_GROUP)
        except shared_cache.RedisUnavailable:
            pass


async def _shared_codes(user_id: UUID) -> frozenset[str]:
    key = f"{_GROUP}:{await shared_cache.generation(_GROUP)}:{user_id}"
    cached = await shared_cache.get_json(key)
    if cached is not None:
        return frozenset(cached)
    codes = await permissionRepository.user_codes(user_id)
    try:
        await shared_cache.set_json(key, sorted(codes), CACHE_SECONDS)
    except shared_cache.RedisUnavailable:
        pass
    return codes


def _local_codes_cached(user_id: UUID, now: float) -> frozenset[str] | None:
    entry = _cache.get(user_id)
    if entry is None or now - entry[0] > CACHE_SECONDS:
        return None
    return entry[1]


async def user_has(user_id: UUID, code: str) -> bool:
    if shared_cache.available():
        try:
            return code in await _shared_codes(user_id)
        except shared_cache.RedisUnavailable:
            pass

    now = time.monotonic()
    codes = _local_codes_cached(user_id, now)
    if codes is None:
        codes = await permissionRepository.user_codes(user_id)
        if len(_cache) >= MAX_CACHED_USERS:
            _cache.clear()
        _cache[user_id] = (now, codes)
    return code in codes

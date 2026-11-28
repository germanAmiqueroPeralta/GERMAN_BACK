import time
from uuid import UUID

from ..repositories.permission_repositories import permissionRepository

# Cache en memoria de los permisos de cada usuario: evita una consulta con 4 JOIN en cada peticion.
# Se vacia al crear, editar o borrar roles, permisos o usuarios. Con varios procesos (workers), los
# demas procesos ven el cambio como maximo CACHE_SECONDS despues. Bloquear o desactivar un usuario
# revoca sus sesiones, y la sesion se valida en cada peticion: eso sigue siendo inmediato.
CACHE_SECONDS = 30
MAX_CACHED_USERS = 10000
_cache: dict[UUID, tuple[float, frozenset[str]]] = {}


def invalidate_permission_cache() -> None:
    _cache.clear()


async def user_has(user_id: UUID, code: str) -> bool:
    now = time.monotonic()
    entry = _cache.get(user_id)
    if entry is None or now - entry[0] > CACHE_SECONDS:
        codes = await permissionRepository.user_codes(user_id)
        if len(_cache) >= MAX_CACHED_USERS:
            _cache.clear()
        _cache[user_id] = (now, codes)
        return code in codes
    return code in entry[1]

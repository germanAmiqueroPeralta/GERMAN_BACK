import asyncio
import logging

import asyncpg

from src.core.config.config import config

from .audit_context import get_audit_context

logger = logging.getLogger(__name__)

# Abrir una conexion nueva cuesta ~0,2 s (en Windows PostgreSQL crea un proceso por conexion),
# asi que se reutilizan desde un pool. Al devolverla, asyncpg deshace cualquier transaccion
# abierta y resetea las variables de sesion (RESET ALL).
POOL_MIN_SIZE = 1
# Por proceso: con N workers se abren hasta N x POOL_MAX_SIZE conexiones (sin pasar de max_connections de PostgreSQL).
POOL_MAX_SIZE = config.db_pool_max_size
POOL_ACQUIRE_TIMEOUT = 15

AUDIT_KEYS = ("app.user_id", "app.device_id", "app.ip_address", "app.user_agent")

_pool: asyncpg.Pool | None = None
_pool_loop: asyncio.AbstractEventLoop | None = None
_pool_lock: asyncio.Lock | None = None


async def _get_pool() -> asyncpg.Pool:
    global _pool, _pool_loop, _pool_lock
    loop = asyncio.get_running_loop()

    # Un pool solo sirve en el event loop donde se creo (scripts y pruebas abren loops nuevos).
    if _pool_loop is not loop:
        _pool, _pool_loop, _pool_lock = None, loop, asyncio.Lock()

    if _pool is None:
        async with _pool_lock:
            if _pool is None:
                _pool = await asyncpg.create_pool(
                    host=config.dbhost,
                    database=config.dbname,
                    user=config.dbuser,
                    password=config.dbpassword,
                    ssl=config.db_sslmode,
                    timeout=10,
                    command_timeout=60,
                    min_size=POOL_MIN_SIZE,
                    max_size=POOL_MAX_SIZE,
                )
                logger.info("Base de datos conectada correctamente")
    return _pool


class PooledConnection:
    """Conexion prestada del pool: se usa igual que una asyncpg.Connection y close() la devuelve."""

    __slots__ = ("_pool", "_conn")

    def __init__(self, pool: asyncpg.Pool, conn: asyncpg.Connection):
        self._pool = pool
        self._conn = conn

    def __getattr__(self, name):
        conn = self._conn
        if conn is None:
            raise asyncpg.InterfaceError("La conexion ya fue cerrada")
        return getattr(conn, name)

    async def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            await self._pool.release(conn)

    def is_closed(self) -> bool:
        return self._conn is None


async def get_connection() -> PooledConnection:
    pool = await _get_pool()
    conn = await pool.acquire(timeout=POOL_ACQUIRE_TIMEOUT)

    try:
        # Se fijan siempre las cuatro claves (vacias si no hay contexto) para que la auditoria
        # nunca herede el usuario de otra peticion que uso antes esta misma conexion.
        audit_context = get_audit_context()
        await conn.execute(
            "SELECT set_config(key, value, false) FROM unnest($1::text[], $2::text[]) AS t(key, value)",
            list(AUDIT_KEYS),
            [audit_context.get(key) or "" for key in AUDIT_KEYS],
        )
    except BaseException:
        await pool.release(conn)
        raise

    return PooledConnection(pool, conn)


async def close_pool(timeout: float = 5) -> None:
    """Cierra el pool al apagar; si alguna conexion no se devuelve a tiempo, lo termina (no bloquea el reinicio)."""
    global _pool
    pool, _pool = _pool, None
    if pool is None:
        return
    try:
        await asyncio.wait_for(pool.close(), timeout)
    except (asyncio.TimeoutError, Exception):
        pool.terminate()

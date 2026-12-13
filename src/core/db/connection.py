import asyncio
import logging
import time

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

# Replica de lectura (DB_READ_HOST). Si no responde, las lecturas vuelven a la principal y no se
# reintenta durante READ_BACKOFF_SECONDS (ninguna peticion espera a una replica caida mas de una vez).
READ_TIMEOUT = 3
READ_BACKOFF_SECONDS = 30

_read_pool: asyncpg.Pool | None = None
_read_pool_loop: asyncio.AbstractEventLoop | None = None
_read_pool_lock: asyncio.Lock | None = None
_read_down_until = 0.0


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
    """Cierra los pools al apagar; si alguna conexion no se devuelve a tiempo, lo termina (no bloquea el reinicio)."""
    global _pool, _read_pool
    pools = (_pool, _read_pool)
    _pool, _read_pool = None, None
    for pool in pools:
        if pool is None:
            continue
        try:
            await asyncio.wait_for(pool.close(), timeout)
        except (asyncio.TimeoutError, Exception):
            pool.terminate()


async def _get_read_pool() -> asyncpg.Pool:
    global _read_pool, _read_pool_loop, _read_pool_lock
    loop = asyncio.get_running_loop()

    if _read_pool_loop is not loop:
        _read_pool, _read_pool_loop, _read_pool_lock = None, loop, asyncio.Lock()

    if _read_pool is None:
        async with _read_pool_lock:
            if _read_pool is None:
                _read_pool = await asyncpg.create_pool(
                    host=config.db_read_host,
                    database=config.dbname,
                    user=config.dbuser,
                    password=config.dbpassword,
                    ssl=config.db_sslmode,
                    timeout=READ_TIMEOUT,
                    command_timeout=60,
                    min_size=POOL_MIN_SIZE,
                    max_size=POOL_MAX_SIZE,
                    server_settings={"default_transaction_read_only": "on"},
                )
                logger.info("Replica de lectura conectada")
    return _read_pool


async def get_read_connection() -> PooledConnection:
    """Conexion de solo lectura para consultas que toleran unos segundos de atraso (replica de lectura).

    Sin DB_READ_HOST, o si la replica no responde, devuelve una conexion a la principal.
    No usar para sesiones, permisos, autorizacion ni para releer lo que se acaba de escribir.
    """
    global _read_down_until
    if not config.db_read_host or time.monotonic() < _read_down_until:
        return await get_connection()

    pool = conn = None
    try:
        pool = await _get_read_pool()
        conn = await pool.acquire(timeout=READ_TIMEOUT)
        await conn.execute("SELECT 1", timeout=READ_TIMEOUT)
    except Exception as err:
        if conn is not None:
            conn.terminate()
            await pool.release(conn)
        _read_down_until = time.monotonic() + READ_BACKOFF_SECONDS
        logger.warning(
            "Replica de lectura no disponible, se usa la principal %s s: %s", READ_BACKOFF_SECONDS, type(err).__name__
        )
        return await get_connection()

    return PooledConnection(pool, conn)

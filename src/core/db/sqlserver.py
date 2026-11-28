import asyncio
import queue
import re
import time

import pymssql

from src.core.config.config import config


class SqlServerUnavailableError(Exception):
    pass


class SqlServerReadOnlyError(Exception):
    pass


READ_ONLY = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
WRITE_WORDS = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|GRANT|REVOKE|DENY|BACKUP|RESTORE|INTO)\b", re.IGNORECASE)


# Abrir una conexion con pymssql cuesta ~0,4 s; se reutilizan las conexiones ociosas
# (cada una la usa un solo hilo a la vez) y se descartan las que llevan mucho sin usarse.
POOL_SIZE = 5
POOL_IDLE_SECONDS = 300
_pool: queue.LifoQueue = queue.LifoQueue(maxsize=POOL_SIZE)


def _connect():
    try:
        return pymssql.connect(
            server=config.mssql_host,
            port=str(config.mssql_port),
            user=config.mssql_user,
            password=config.mssql_password,
            database=config.mssql_db,
            login_timeout=5,
            timeout=20,
            charset="UTF-8",
            as_dict=True,
            encryption=config.mssql_encryption,
        )
    except pymssql.Error as err:
        raise SqlServerUnavailableError("No se pudo conectar con HIS-MINSA (SQL Server)") from err


def _close(conn) -> None:
    try:
        conn.close()
    except pymssql.Error:
        pass


def _acquire():
    while True:
        try:
            conn, last_used = _pool.get_nowait()
        except queue.Empty:
            return _connect(), False
        if time.monotonic() - last_used <= POOL_IDLE_SECONDS:
            return conn, True
        _close(conn)


def _release(conn) -> None:
    try:
        _pool.put_nowait((conn, time.monotonic()))
    except queue.Full:
        _close(conn)


def _execute(conn, query: str, params: tuple) -> list[dict]:
    cursor = conn.cursor()
    try:
        cursor.execute(query, params)
        return cursor.fetchall()
    finally:
        cursor.close()


def _fetch(query: str, params: tuple) -> list[dict]:
    conn, reused = _acquire()
    try:
        rows = _execute(conn, query, params)
    except (pymssql.OperationalError, pymssql.InterfaceError):
        _close(conn)
        if not reused:
            raise
        # La conexion reutilizada pudo haberse caido (p. ej. SQL Server reinicio): un reintento con una nueva.
        conn = _connect()
        try:
            rows = _execute(conn, query, params)
        except pymssql.Error:
            _close(conn)
            raise
    except pymssql.Error:
        _close(conn)
        raise

    _release(conn)
    return rows


# Circuit breaker: si HIS no responde, durante BREAKER_SECONDS se contesta "no disponible" al instante
# en vez de esperar el login_timeout (5 s) en cada peticion. Pasado ese tiempo se vuelve a intentar.
BREAKER_SECONDS = 30
_down_until = 0.0


def his_available() -> bool:
    return time.monotonic() >= _down_until


def reset_breaker() -> None:
    global _down_until
    _down_until = 0.0


async def sqlserver_fetch(query: str, params: tuple = ()) -> list[dict]:
    global _down_until
    if not READ_ONLY.match(query) or WRITE_WORDS.search(query):
        raise SqlServerReadOnlyError("HIS-MINSA es de solo lectura: solo se permiten consultas SELECT")

    if not config.mssql_user:
        raise SqlServerUnavailableError("HIS-MINSA (SQL Server) no esta configurado: faltan MSSQL_USER / MSSQL_PASSWORD en el .env")

    if not his_available():
        raise SqlServerUnavailableError("No se pudo conectar con HIS-MINSA (SQL Server)")

    try:
        return await asyncio.to_thread(_fetch, query, params)
    except SqlServerUnavailableError:
        _down_until = time.monotonic() + BREAKER_SECONDS
        raise


def placeholders(count: int) -> str:
    return ", ".join(["%s"] * count)

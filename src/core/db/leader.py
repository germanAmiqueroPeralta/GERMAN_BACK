"""Tareas de fondo en un solo proceso aunque el servidor corra con varios workers.

Cada worker intenta tomar un advisory lock de PostgreSQL con una conexion propia (fuera del pool).
Solo el que lo obtiene ejecuta las tareas (sellar y verificar la auditoria, recalcular la cobertura
de HIS); los demas reintentan cada RETRY_SECONDS por si el lider se cae. PostgreSQL libera el lock
solo cuando la conexion del lider se cierra.
"""

import asyncio
import logging
import os
from typing import Awaitable, Callable

import asyncpg

from ..config.config import config

logger = logging.getLogger(__name__)

LOCK_KEY = 0x5C1C_4A00  # numero fijo que identifica el lock de las tareas de fondo de SICNA
RETRY_SECONDS = 60
HEARTBEAT_SECONDS = 30


async def _connect() -> asyncpg.Connection:
    return await asyncpg.connect(
        host=config.dbhost,
        database=config.dbname,
        user=config.dbuser,
        password=config.dbpassword,
        ssl=config.db_sslmode,
        timeout=10,
    )


async def run_as_leader(job: Callable[[], Awaitable[None]]) -> None:
    """Ejecuta `job` solo en el proceso que tenga el lock; nunca termina (cancelar la tarea para parar)."""
    while True:
        conn = None
        task = None
        try:
            conn = await _connect()
            if await conn.fetchval("SELECT pg_try_advisory_lock($1)", LOCK_KEY):
                logger.info(f"Proceso {os.getpid()}: ejecuta las tareas de fondo")
                task = asyncio.create_task(job())
                while not task.done():
                    await asyncio.sleep(HEARTBEAT_SECONDS)
                    await conn.fetchval("SELECT 1")  # si la conexion se cae, se pierde el lock: dejar de ser lider
                task.result()
        except asyncio.CancelledError:
            raise
        except Exception as err:
            logger.error(f"Tareas de fondo detenidas en el proceso {os.getpid()}: {type(err).__name__}: {err}")
        finally:
            if task is not None and not task.done():
                task.cancel()
            if conn is not None:
                try:
                    await conn.close()
                except Exception:
                    pass
        await asyncio.sleep(RETRY_SECONDS)

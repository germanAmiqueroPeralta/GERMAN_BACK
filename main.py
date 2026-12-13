import logging
import time
from contextlib import asynccontextmanager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logging.Formatter.converter = time.gmtime

import asyncio

from src.core.cache import shared_cache
from src.core.config.config import config
from src.core.db import audit_chain
from src.core.db.connection import close_pool, get_connection
from src.core.db.leader import run_as_leader
from src.core.http.exception_handlers import register_exception_handlers
from src.core.http.instance_header import InstanceHeaderMiddleware
from src.core.logger.logger import logger
from src.core.storage.file_storage import secure_existing_files
from src.modules.audit_log.handlers.audit_log_verify_handler import verify_and_alert
from src.modules.his.services.his_coverage_service import coverage_loop
from src.core.routes.routes import router as api_router
from src.core.security.auth_middleware import AuthMiddleware
from src.core.security.security_headers import SecurityHeadersMiddleware

from fastapi import FastAPI

config.ensure_valid()


async def background_jobs() -> None:
    """Tareas de fondo: con varios workers las ejecuta un solo proceso (ver src/core/db/leader.py)."""
    try:
        await verify_and_alert()
    except Exception as err:
        logger.error(f"No se pudo verificar la cadena de auditoria: {err}")
    await asyncio.gather(audit_chain.seal_loop(verify_and_alert), coverage_loop())


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = await get_connection()
    await conn.close()
    try:
        secure_existing_files()  # solo en modo local; con S3 no hace nada
    except OSError as err:
        logger.error(f"No se pudieron ajustar los permisos de UPLOAD_DIR: {err}")
    if config.redis_url:
        if await shared_cache.ping():
            logger.info("Redis conectado: cache de lectura y limites de intentos compartidos entre servidores")
        else:
            logger.warning("Redis configurado pero no responde: se usa la memoria de cada proceso hasta que vuelva")
    logger.info(f"Evidencias en: {'S3 s3://' + config.s3_bucket + '/' + config.s3_prefix if config.storage_backend == 's3' else 'disco local (UPLOAD_DIR)'}")
    jobs = asyncio.create_task(run_as_leader(background_jobs))
    yield
    jobs.cancel()
    await shared_cache.close()
    await close_pool()


docs = not config.is_production
app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if docs else None,
    redoc_url="/redoc" if docs else None,
    openapi_url="/openapi.json" if docs else None,
)

register_exception_handlers(app)
app.add_middleware(AuthMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
# La mas externa: X-Instance tambien en los 401 de AuthMiddleware (ver src/core/http/instance_header.py).
app.add_middleware(InstanceHeaderMiddleware)
app.include_router(api_router, prefix="/api")


@app.get("/api")
def root():
    return {
        "message": "servidor corriendo correctamente",
        "status": 200,
    }

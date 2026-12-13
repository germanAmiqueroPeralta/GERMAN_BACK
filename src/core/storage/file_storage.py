"""Archivos de evidencias: disco local (UPLOAD_DIR) o S3 (STORAGE_BACKEND=s3).

En AWS hay varios servidores detras del ALB: un archivo guardado en el disco de uno no se veria desde
los demas, por eso alli se usa S3 (bucket privado, cifrado SSE-S3). Las rutas relativas
("claims/<id>/<id>.pdf") son las mismas en los dos modos y son las que guarda la base de datos.
"""

import asyncio
import os
from pathlib import Path

from ..config.config import config

_s3_client = None


def uses_s3() -> bool:
    return config.storage_backend == "s3"


def upload_root() -> Path:
    return Path(config.upload_dir).resolve()


def resolve_path(relative_path: str) -> Path:
    base = upload_root()
    path = (base / relative_path).resolve()

    if not path.is_relative_to(base):
        raise ValueError(f"Ruta fuera del directorio de subida: {relative_path}")

    return path


def s3_key(relative_path: str) -> str:
    """Clave de S3 de una ruta relativa; rechaza rutas absolutas o con '..' (igual que resolve_path)."""
    parts = relative_path.replace("\\", "/").split("/")
    if any(p in ("..", ".", "") for p in parts):
        raise ValueError(f"Ruta fuera del directorio de subida: {relative_path}")
    return config.s3_prefix + "/".join(parts)


def _s3():
    global _s3_client
    if _s3_client is None:
        import boto3  # solo se carga en modo s3
        from botocore.config import Config as BotoConfig

        # Credenciales: el rol de la EC2 (IMDSv2). Reintentos estandar y tiempos cortos: una descarga
        # nunca deja colgado un proceso del backend.
        _s3_client = boto3.client(
            "s3",
            region_name=config.s3_region or None,
            config=BotoConfig(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=3, read_timeout=20),
        )
    return _s3_client


def _make_private_dirs(path: Path) -> None:
    base = upload_root()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    current = path
    while current != base and current.is_relative_to(base):
        os.chmod(current, 0o700)
        current = current.parent
    os.chmod(base, 0o700)


def _write(path: Path, content: bytes) -> None:
    _make_private_dirs(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(content)
    os.chmod(path, 0o600)


def _read_local(relative_path: str) -> bytes:
    path = resolve_path(relative_path)
    if not path.is_file():
        raise FileNotFoundError(relative_path)
    return path.read_bytes()


def _s3_put(relative_path: str, content: bytes) -> None:
    _s3().put_object(
        Bucket=config.s3_bucket, Key=s3_key(relative_path), Body=content, ServerSideEncryption="AES256"
    )


def _s3_get(relative_path: str) -> bytes:
    client = _s3()
    try:
        return client.get_object(Bucket=config.s3_bucket, Key=s3_key(relative_path))["Body"].read()
    except client.exceptions.NoSuchKey as err:
        raise FileNotFoundError(relative_path) from err


def _s3_delete(relative_path: str) -> None:
    _s3().delete_object(Bucket=config.s3_bucket, Key=s3_key(relative_path))


def secure_existing_files() -> None:
    if uses_s3():
        return
    base = upload_root()
    if not base.is_dir():
        return
    os.chmod(base, 0o700)
    for root, dirs, files in os.walk(base):
        for name in dirs:
            os.chmod(Path(root) / name, 0o700)
        for name in files:
            os.chmod(Path(root) / name, 0o600)


async def save_file(relative_path: str, content: bytes) -> None:
    if uses_s3():
        await asyncio.to_thread(_s3_put, relative_path, content)
    else:
        await asyncio.to_thread(_write, resolve_path(relative_path), content)


async def read_file(relative_path: str) -> bytes:
    """Contenido del archivo; FileNotFoundError si no existe."""
    if uses_s3():
        return await asyncio.to_thread(_s3_get, relative_path)
    return await asyncio.to_thread(_read_local, relative_path)


async def delete_file(relative_path: str) -> None:
    if uses_s3():
        await asyncio.to_thread(_s3_delete, relative_path)
    else:
        await asyncio.to_thread(resolve_path(relative_path).unlink, True)

import os
import tempfile

from ....core.config.config import config
from ....core.security.password import generate_password, hash_password

USERS = [
    {
        "username": "admin",
        "password": "Admin123!",
        "role_name": "admin",
        "full_name": "Administrador General",
        "dni": "10000001",
        "phone": "900000001",
        "email": "admin@sicna.local",
    },
    {
        "username": "coordinador",
        "password": "Coord123!",
        "role_name": "health_staff",
        "full_name": "Coordinador de Salud",
        "dni": "10000002",
        "phone": "900000002",
        "email": "coordinador@sicna.local",
    },
    {
        "username": "usuario",
        "password": "Usuario123!",
        "role_name": "guardian",
        "full_name": "Usuario Apoderado",
        "dni": "10000003",
        "phone": "900000003",
        "email": "usuario@sicna.local",
    },
]


def write_credentials_file(credentials: list[tuple[str, str]]) -> str:
    """Guarda las contrasenas generadas en un archivo nuevo legible solo por el dueno (0600).

    En produccion las contrasenas NUNCA se imprimen (la salida del seed termina en logs de CI o de
    contenedores). El operador lee el archivo, entrega cada contrasena por un canal seguro y lo borra.
    """
    fd, path = tempfile.mkstemp(prefix="sicna-seed-credentials-", suffix=".txt")
    try:
        os.chmod(path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("# Contrasenas iniciales generadas por el seed. Entregalas por un canal seguro y BORRA este archivo.\n")
            for username, password in credentials:
                f.write(f"{username}\t{password}\n")
    except BaseException:
        os.unlink(path)
        raise
    return path


def report_created(username: str, password: str, generated: list[tuple[str, str]]) -> None:
    if config.is_production:
        generated.append((username, password))
        print(f"usuario creado: {username} (contrasena aleatoria, no se muestra)")
    else:
        # Solo en desarrollo: contrasenas fijas y conocidas de los datos de prueba.
        print(f"usuario creado: {username} / {password}")


async def seed_users(conn, role_ids: dict) -> dict[str, object]:
    user_ids = {}
    generated: list[tuple[str, str]] = []

    for u in USERS:
        existing = await conn.fetchval("SELECT id FROM users WHERE username = $1", u["username"])

        if existing is not None:
            print(f"usuario ya existe: {u['username']} -> {existing}")
            user_ids[u["username"]] = existing
            continue

        password = generate_password() if config.is_production else u["password"]
        user_ids[u["username"]] = await conn.fetchval(
            """
            INSERT INTO users (username, password_hash, role_id, full_name, dni, phone, email,
                               terms_accepted, terms_version, terms_accepted_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, TRUE, '1.0', NOW())
            RETURNING id
            """,
            u["username"],
            hash_password(password),
            role_ids[u["role_name"]],
            u["full_name"],
            u["dni"],
            u["phone"],
            u["email"],
        )
        report_created(u["username"], password, generated)

    if generated:
        path = write_credentials_file(generated)
        print(f"contrasenas generadas guardadas en {path} (permisos 0600): entregalas por un canal seguro y borra el archivo")

    return user_ids

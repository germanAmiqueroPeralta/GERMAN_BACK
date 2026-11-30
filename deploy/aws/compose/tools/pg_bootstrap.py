"""Crea (o actualiza la contrasena de) el rol de aplicacion de PostgreSQL ANTES de las migraciones.

init.sql y las migraciones solo dan permisos a `sicna_app` si el rol ya existe; por eso se crea primero.
Corre dentro de la imagen de srs-back (asyncpg) conectado como el dueno del esquema (DB_ADMIN_USER).

Variables: DB_HOST, DB_NAME, DB_SSLMODE, DB_ADMIN_USER, DB_ADMIN_PASSWORD, DB_USER (rol de la app),
DB_PASSWORD (su contrasena). Nunca imprime contrasenas.
"""

import asyncio
import os
import sys

import asyncpg


def env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        print(f"Falta la variable {name}", file=sys.stderr)
        sys.exit(2)
    return value


async def main() -> int:
    app_user = env("DB_USER")
    if app_user == env("DB_ADMIN_USER"):
        print("DB_USER y DB_ADMIN_USER deben ser distintos (la app no usa el dueno del esquema)", file=sys.stderr)
        return 2
    conn = await asyncpg.connect(
        host=env("DB_HOST"),
        port=int(os.environ.get("DB_PORT", "5432")),
        database=env("DB_NAME"),
        user=env("DB_ADMIN_USER"),
        password=env("DB_ADMIN_PASSWORD"),
        ssl=os.environ.get("DB_SSLMODE", "require"),
        timeout=15,
    )
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", app_user)
        # format(%I, %L) cita el nombre y la contrasena del lado del servidor (sin concatenar en Python).
        # Al crear se fijan los atributos restrictivos. Al actualizar solo se cambia LOGIN/PASSWORD: en RDS
        # el usuario maestro no es SUPERUSER y PostgreSQL rechaza mencionar (NO)SUPERUSER en un ALTER ROLE.
        template = (
            "ALTER ROLE %I WITH LOGIN PASSWORD %L"
            if exists
            else "CREATE ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L"
        )
        statement = await conn.fetchval("SELECT format($3::text, $1::text, $2::text)", app_user, env("DB_PASSWORD"), template)
        await conn.execute(statement)
        db = env("DB_NAME")
        await conn.execute(await conn.fetchval("SELECT format('GRANT CONNECT ON DATABASE %I TO %I', $1::text, $2::text)", db, app_user))
        await conn.execute(await conn.fetchval("SELECT format('GRANT USAGE ON SCHEMA public TO %I', $1::text)", app_user))
        print(f"rol {app_user}: {'contrasena actualizada' if exists else 'creado'} (CONNECT + USAGE en public)")
    finally:
        await conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

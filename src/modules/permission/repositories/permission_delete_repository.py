from uuid import UUID

from ....core.db.connection import get_connection


async def delete_permission(permission_id: UUID) -> str:
    """Borra el permiso solo si ningun rol lo tiene; devuelve 'deleted', 'not_found' o 'in_use'.

    FOR UPDATE bloquea la fila del permiso: una asignacion concurrente a un rol (INSERT en
    role_permission, que toma FOR KEY SHARE por la FK) espera, asi el borrado nunca cae en cascada.
    """
    conn = await get_connection()

    try:
        async with conn.transaction():
            found = await conn.fetchval("SELECT id FROM permissions WHERE id = $1 FOR UPDATE", permission_id)
            if found is None:
                return "not_found"

            in_use = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM role_permission WHERE permission_id = $1)", permission_id)
            if in_use:
                return "in_use"

            await conn.execute("DELETE FROM permissions WHERE id = $1", permission_id)
            return "deleted"

    finally:
        await conn.close()

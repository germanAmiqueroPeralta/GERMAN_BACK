from uuid import UUID

from ....core.db.connection import get_connection


async def get_user_permission_codes(user_id: UUID) -> frozenset[str]:
    """Codigos de permiso vigentes del usuario (vacio si el usuario o su rol estan inactivos o bloqueados)."""
    conn = await get_connection()

    try:
        rows = await conn.fetch(
            """
            SELECT p.code
            FROM users u
            JOIN roles r ON r.id = u.role_id
            JOIN role_permission rp ON rp.role_id = r.id
            JOIN permissions p ON p.id = rp.permission_id
            WHERE u.id = $1
              AND u.active AND NOT u.blocked
              AND r.is_active
            """,
            user_id,
        )
        return frozenset(row["code"] for row in rows)

    finally:
        await conn.close()

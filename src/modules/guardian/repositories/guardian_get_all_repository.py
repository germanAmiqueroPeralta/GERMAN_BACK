from uuid import UUID

from ....core.db.connection import get_connection
from ..domain.guardian_domain import Guardian

# Un padre pertenece al territorio de sus hijos (spec 007): vinculos de SICNA o de HIS, verificados o pendientes.
LINKED_TO_SCOPE = """
    (id IN (SELECT guardian_id FROM child_guardian WHERE child_id = ANY($1::uuid[]))
     OR id IN (SELECT guardian_id FROM guardian_his_children WHERE document_number = ANY($2::varchar[])))
"""


async def get_all_guardians(child_ids: list[UUID] | None = None, his_documents: list[str] | None = None) -> list[Guardian]:
    """child_ids / his_documents: ninos del alcance territorial; ambos None = toda la red."""
    conn = await get_connection()

    try:
        if child_ids is None and his_documents is None:
            rows = await conn.fetch(
                """
                SELECT id, full_name, dni, phone, email, user_id, active,
                       created_at, updated_at
                FROM guardians
                WHERE active = true
                ORDER BY full_name
                """
            )
        else:
            rows = await conn.fetch(
                f"""
                SELECT id, full_name, dni, phone, email, user_id, active,
                       created_at, updated_at
                FROM guardians
                WHERE active = true AND {LINKED_TO_SCOPE}
                ORDER BY full_name
                """,
                child_ids or [],
                his_documents or [],
            )

        return [Guardian.from_row(row) for row in rows]

    finally:
        await conn.close()


async def is_guardian_linked_to(guardian_id: UUID, child_ids: list[UUID], his_documents: list[str]) -> bool:
    conn = await get_connection()

    try:
        return bool(
            await conn.fetchval(
                f"SELECT EXISTS (SELECT 1 FROM guardians WHERE id = $3 AND {LINKED_TO_SCOPE})",
                child_ids or [],
                his_documents or [],
                guardian_id,
            )
        )

    finally:
        await conn.close()

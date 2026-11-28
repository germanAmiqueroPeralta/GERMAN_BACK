from typing import Optional
from uuid import UUID

from ....core.db.connection import get_connection


async def get_excluded_documents(guardian_id: UUID) -> set[str]:
    conn = await get_connection()
    try:
        rows = await conn.fetch("SELECT document_number FROM guardian_his_exclusions WHERE guardian_id = $1", guardian_id)
        return {row["document_number"] for row in rows}
    finally:
        await conn.close()


async def add_exclusion(guardian_id: UUID, document_number: str, excluded_by: Optional[UUID]) -> None:
    conn = await get_connection()
    try:
        await conn.execute(
            """
            INSERT INTO guardian_his_exclusions (guardian_id, document_number, excluded_by)
            VALUES ($1, $2, $3)
            ON CONFLICT (guardian_id, document_number) DO NOTHING
            """,
            guardian_id,
            document_number,
            excluded_by,
        )
    finally:
        await conn.close()


async def remove_exclusion(guardian_id: UUID, document_number: str) -> None:
    conn = await get_connection()
    try:
        await conn.execute(
            "DELETE FROM guardian_his_exclusions WHERE guardian_id = $1 AND document_number = $2", guardian_id, document_number
        )
    finally:
        await conn.close()

from uuid import UUID

from ....core.db.connection import get_connection
from ..domain.claim_domain import Claim


async def get_all_claims(
    child_id: UUID | None,
    requester_user_id: UUID | None,
    status: str | None,
    his_document: str | None = None,
    child_ids: list[UUID] | None = None,
    his_documents: list[str] | None = None,
) -> list[Claim]:
    """child_ids / his_documents: ninos del alcance territorial; ambos None = toda la red."""
    conn = await get_connection()
    scoped = child_ids is not None or his_documents is not None

    try:
        rows = await conn.fetch(
            """
            SELECT id, child_id, requester_user_id, requester_dni, child_dni, child_identifier, his_document,
                   health_facility_id, service_id, attention_date, message,
                   status, response, reviewed_by, reviewed_at, created_at, updated_at
            FROM claims
            WHERE ($1::uuid IS NULL OR child_id = $1)
              AND ($2::uuid IS NULL OR requester_user_id = $2)
              AND ($3::claim_status IS NULL OR status = $3::claim_status)
              AND ($4::varchar IS NULL OR his_document = $4)
              AND (NOT $5::boolean OR child_id = ANY($6::uuid[]) OR his_document = ANY($7::varchar[]))
            ORDER BY created_at DESC
            """,
            child_id,
            requester_user_id,
            status,
            his_document,
            scoped,
            child_ids or [],
            his_documents or [],
        )

        return [Claim.from_row(row) for row in rows]

    finally:
        await conn.close()

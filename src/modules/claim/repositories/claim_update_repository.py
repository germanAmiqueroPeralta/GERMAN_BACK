from ....core.db.connection import get_connection
from ..domain.claim_domain import Claim


async def update_claim(claim: Claim) -> Claim | None:
    # `message` no se actualiza nunca: es el relato del padre (spec 005, FR-011).
    conn = await get_connection()

    try:
        row = await conn.fetchrow(
            """
            UPDATE claims
            SET health_facility_id = $1,
                service_id = $2,
                attention_date = $3,
                status = $4,
                response = $5,
                reviewed_by = $6,
                reviewed_at = $7
            WHERE id = $8
            RETURNING id, child_id, requester_user_id, requester_dni, child_dni, child_identifier, his_document,
                      health_facility_id, service_id, attention_date, message,
                      status, response, reviewed_by, reviewed_at, created_at, updated_at
            """,
            claim.health_facility_id,
            claim.service_id,
            claim.attention_date,
            claim.status,
            claim.response,
            claim.reviewed_by,
            claim.reviewed_at,
            claim.id,
        )

        if row is None:
            return None

        return Claim.from_row(row)

    finally:
        await conn.close()

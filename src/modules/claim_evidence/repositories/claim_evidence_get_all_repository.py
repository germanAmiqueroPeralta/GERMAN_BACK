from uuid import UUID

from ....core.db.connection import get_connection
from ..domain.claim_evidence_domain import ClaimEvidence


async def get_all_claim_evidences(claim_id: UUID | None, claim_ids: list[UUID] | None = None) -> list[ClaimEvidence]:
    """claim_ids: reclamos del alcance territorial (None = toda la red)."""
    conn = await get_connection()

    try:
        rows = await conn.fetch(
            """
            SELECT id, claim_id, original_name, storage_path, mime_type, size_bytes, created_at, sha256
            FROM claim_evidences
            WHERE ($1::uuid IS NULL OR claim_id = $1)
              AND ($2::uuid[] IS NULL OR claim_id = ANY($2::uuid[]))
            ORDER BY claim_id, created_at
            """,
            claim_id,
            claim_ids,
        )

        return [ClaimEvidence.from_row(row) for row in rows]

    finally:
        await conn.close()

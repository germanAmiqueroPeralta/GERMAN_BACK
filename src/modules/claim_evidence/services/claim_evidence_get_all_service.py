from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...claim.services.claims_service import claimService
from ..domain.claim_evidence_domain import ClaimEvidence
from ..repositories.claim_evidence_repositories import claimEvidenceRepository


async def get_all(claim_id: UUID | None, scope: TerritorialScope | None = None) -> list[ClaimEvidence]:
    if scope is None or scope.unrestricted:
        return await claimEvidenceRepository.get_all(claim_id)

    # La evidencia hereda el territorio de su reclamo (spec 007).
    if claim_id is not None:
        if await claimService.get_by_id(claim_id, scope) is None:
            return []
        return await claimEvidenceRepository.get_all(claim_id)

    claim_ids = [claim.id for claim in await claimService.get_all(None, None, None, scope=scope)]
    if not claim_ids:
        return []
    return await claimEvidenceRepository.get_all(None, claim_ids)

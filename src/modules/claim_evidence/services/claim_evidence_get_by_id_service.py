from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...claim.services.claims_service import claimService
from ..domain.claim_evidence_domain import ClaimEvidence
from ..repositories.claim_evidence_repositories import claimEvidenceRepository


async def get_by_id(claim_evidence_id: UUID, scope: TerritorialScope | None = None) -> ClaimEvidence | None:
    evidence = await claimEvidenceRepository.get_by_id(claim_evidence_id)

    # Fuera del alcance territorial = no encontrada (tambien para la descarga, spec 007).
    if evidence is not None and scope is not None and not scope.unrestricted:
        if await claimService.get_by_id(evidence.claim_id, scope) is None:
            return None

    return evidence

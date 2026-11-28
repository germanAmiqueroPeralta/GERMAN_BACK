from uuid import UUID

from ...child.services.children_service import childService
from ...claim.domain.claim_domain import Claim
from ...claim.domain.claim_errors import ClaimValidationError
from ...claim.services.claims_service import claimService
from ...claim_evidence.domain.claim_evidence_domain import ClaimEvidence
from ...claim_evidence.services.claim_evidences_service import claimEvidenceService
from ..domain.portal_errors import PortalNotFoundError
from ...his.services.his_service import hisService
from .portal_access_service import ensure_own_child, ensure_own_claim, ensure_own_his_child


async def list_claims(user_id: UUID) -> dict:
    claims = await claimService.get_all(None, user_id, None)
    evidences = []

    for claim in claims:
        evidences += await claimEvidenceService.get_all(claim.id)

    return {
        "claims": [claim.to_dict() for claim in claims],
        "evidences": [evidence.to_dict() for evidence in evidences],
    }


MAX_OPEN_CLAIMS_PER_CHILD = 3
OPEN_STATUSES = ("pending", "in_review")


async def create_claim(user_id: UUID, claim: Claim) -> Claim:
    if claim.child_id is None:
        return await create_his_claim(user_id, claim)

    guardian = await ensure_own_child(user_id, claim.child_id)
    open_claims = [c for c in await claimService.get_all(claim.child_id, None, None) if c.status in OPEN_STATUSES]

    if len(open_claims) >= MAX_OPEN_CLAIMS_PER_CHILD:
        raise ClaimValidationError(
            f"Tu hijo ya tiene {len(open_claims)} reclamos sin resolver. Espera la respuesta del establecimiento antes de enviar otro"
        )

    child = await childService.get_by_id(claim.child_id)

    claim.requester_user_id = user_id
    claim.requester_dni = guardian.dni

    if claim.health_facility_id is None and child is not None:
        claim.health_facility_id = child.health_facility_id

    return await claimService.create(claim)


async def create_his_claim(user_id: UUID, claim: Claim) -> Claim:
    """Reclamo por un hijo de HIS-MINSA: debe estar vinculado (y verificado) a este padre."""
    guardian = await ensure_own_his_child(user_id, claim.his_document)
    open_claims = [
        c for c in await claimService.get_all(None, None, None, claim.his_document) if c.status in OPEN_STATUSES
    ]
    if len(open_claims) >= MAX_OPEN_CLAIMS_PER_CHILD:
        raise ClaimValidationError(
            f"Tu hijo ya tiene {len(open_claims)} reclamos sin resolver. Espera la respuesta del establecimiento antes de enviar otro"
        )

    # Para identificar al nino en la bandeja del establecimiento: su nombre de HIS (si lo hay) o su documento.
    try:
        found = await hisService.find_child(claim.his_document)
    except Exception:
        found = None
    name = " ".join(p for p in ((found.first_names, found.last_names) if found else ()) if p)

    claim.requester_user_id = user_id
    claim.requester_dni = guardian.dni
    claim.child_dni = claim.his_document
    claim.child_identifier = f"{name} ({claim.his_document})" if name else claim.his_document
    claim.health_facility_id = None
    return await claimService.create(claim)


async def upload_evidence(user_id: UUID, claim_id: UUID, original_name: str, content: bytes) -> ClaimEvidence:
    await ensure_own_claim(user_id, claim_id)
    return await claimEvidenceService.create(claim_id, original_name, content)


async def get_evidence(user_id: UUID, evidence_id: UUID) -> ClaimEvidence:
    evidence = await claimEvidenceService.get_by_id(evidence_id)

    if evidence is None:
        raise PortalNotFoundError("Evidencia no encontrada")

    await ensure_own_claim(user_id, evidence.claim_id)
    return evidence

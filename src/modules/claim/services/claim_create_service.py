from ...child.services.children_service import childService
from ..domain.claim_domain import Claim
from ..domain.claim_errors import ClaimValidationError
from ..repositories.claim_repositories import claimRepository
from .claim_validate_service import validate_claim


async def create(claim: Claim) -> Claim:
    if claim.child_id is None:
        # Nino de HIS-MINSA: quien llama ya verifico que es hijo del padre (portal).
        if not claim.his_document:
            raise ClaimValidationError("Indica el nino del reclamo")
        claim.child_dni = claim.child_dni or claim.his_document
        claim.child_identifier = claim.child_identifier or claim.his_document
        await validate_claim(claim, None)
        return await claimRepository.create(claim)

    child = await childService.get_by_id(claim.child_id)

    if child is None:
        raise ClaimValidationError("El child_id indicado no existe")

    if not child.active:
        raise ClaimValidationError("El nino indicado esta inactivo")

    if not claim.child_identifier:
        claim.child_identifier = child.padron_code

    if claim.child_dni is None:
        claim.child_dni = child.dni

    await validate_claim(claim, None)
    return await claimRepository.create(claim)

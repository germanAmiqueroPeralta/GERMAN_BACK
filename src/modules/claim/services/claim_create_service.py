from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ..domain.claim_domain import Claim
from ..domain.claim_errors import ClaimValidationError
from ..repositories.claim_repositories import claimRepository
from .claim_scope_service import his_child_in_scope
from .claim_validate_service import validate_claim


async def create(claim: Claim, scope: TerritorialScope | None = None) -> Claim:
    if claim.child_id is None:
        # Nino de HIS-MINSA: quien llama ya verifico que es hijo del padre (portal).
        if not claim.his_document:
            raise ClaimValidationError("Indica el nino del reclamo")
        # El personal solo registra reclamos de ninos de su territorio (spec 007).
        if not await his_child_in_scope(claim.his_document, scope):
            raise ClaimValidationError("El nino indicado no existe")
        claim.child_dni = claim.child_dni or claim.his_document
        claim.child_identifier = claim.child_identifier or claim.his_document
        await validate_claim(claim, None)
        return await claimRepository.create(claim)

    # Un nino fuera del alcance territorial se trata como inexistente (spec 007).
    child = await (childService.get_by_id(claim.child_id, scope) if scope is not None else childService.get_by_id(claim.child_id))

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

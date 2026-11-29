from datetime import date

from ...care_service.services.care_services_service import careServiceService
from ...health_facility.services.health_facilities_service import healthFacilityService
from ..domain.claim_domain import CLAIM_STATUS_LABELS, CLOSED_STATUSES, Claim, can_transition
from ..domain.claim_errors import ClaimValidationError


async def validate_claim(claim: Claim, current: Claim | None) -> None:
    if claim.attention_date is not None and claim.attention_date > date.today():
        raise ClaimValidationError("attention_date no puede ser futura")

    if current is not None:
        validate_review(claim, current)

    if claim.status in CLOSED_STATUSES and not (claim.response or "").strip():
        raise ClaimValidationError("Para resolver o rechazar un reclamo debe enviar response")

    if claim.service_id is not None and (current is None or claim.service_id != current.service_id):
        if await careServiceService.get_by_id(claim.service_id) is None:
            raise ClaimValidationError("El service_id indicado no existe")

    if claim.health_facility_id is not None and (
        current is None or claim.health_facility_id != current.health_facility_id
    ):
        if await healthFacilityService.get_by_id(claim.health_facility_id) is None:
            raise ClaimValidationError("El health_facility_id indicado no existe")


def validate_review(claim: Claim, current: Claim) -> None:
    """Reglas de la revision del personal (spec 005, FR-011/FR-012)."""
    # El mensaje es el relato del padre: el personal no lo puede cambiar.
    if claim.message != current.message:
        raise ClaimValidationError("El mensaje del reclamo es del padre y no se puede modificar")

    if current.status in CLOSED_STATUSES:
        if claim.status != current.status:
            raise ClaimValidationError(
                f"El reclamo ya esta {CLAIM_STATUS_LABELS[current.status].lower()} y no se puede reabrir ni cambiar de estado"
            )
        if claim.response != current.response:
            raise ClaimValidationError("No se puede modificar la respuesta de un reclamo cerrado")

    if not can_transition(current.status, claim.status):
        raise ClaimValidationError(
            f"No se puede pasar un reclamo de {CLAIM_STATUS_LABELS[current.status]} a {CLAIM_STATUS_LABELS[claim.status]}"
        )

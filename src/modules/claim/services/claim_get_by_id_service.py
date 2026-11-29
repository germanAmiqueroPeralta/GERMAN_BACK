from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.claim_domain import Claim
from ..repositories.claim_repositories import claimRepository
from .claim_scope_service import is_visible


async def get_by_id(claim_id: UUID, scope: TerritorialScope | None = None) -> Claim | None:
    claim = await claimRepository.get_by_id(claim_id)
    # Fuera del alcance territorial = no encontrado (spec 007).
    if claim is not None and not await is_visible(claim, scope):
        return None
    return claim

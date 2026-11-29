from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.guardian_domain import Guardian
from ..repositories.guardian_repositories import guardianRepository
from .guardian_scope_service import is_visible


async def get_by_id(guardian_id: UUID, scope: TerritorialScope | None = None) -> Guardian | None:
    guardian = await guardianRepository.get_by_id(guardian_id)
    if guardian is not None and not await is_visible(guardian_id, scope):
        return None
    return guardian

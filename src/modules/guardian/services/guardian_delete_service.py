from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..repositories.guardian_repositories import guardianRepository
from .guardian_scope_service import is_visible


async def delete(guardian_id: UUID, scope: TerritorialScope | None = None) -> str:
    if not await is_visible(guardian_id, scope):
        return "not_found"
    return await guardianRepository.delete(guardian_id)

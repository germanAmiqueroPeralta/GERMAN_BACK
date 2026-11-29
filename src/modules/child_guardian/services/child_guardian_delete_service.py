from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..repositories.child_guardian_repositories import childGuardianRepository
from .child_guardian_scope_service import child_in_scope


async def delete(child_id: UUID, guardian_id: UUID, scope: TerritorialScope | None = None) -> str:
    if not await child_in_scope(child_id, scope):
        return "not_found"
    return await childGuardianRepository.delete(child_id, guardian_id)

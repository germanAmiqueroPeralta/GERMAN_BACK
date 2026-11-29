from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_guardian_domain import ChildGuardian
from ..repositories.child_guardian_repositories import childGuardianRepository
from .child_guardian_scope_service import child_in_scope


async def get_by_id(child_id: UUID, guardian_id: UUID, scope: TerritorialScope | None = None) -> ChildGuardian | None:
    if not await child_in_scope(child_id, scope):
        return None
    return await childGuardianRepository.get_by_id(child_id, guardian_id)

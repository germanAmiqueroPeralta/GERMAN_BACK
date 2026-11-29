from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_guardian_domain import ChildGuardian
from ..repositories.child_guardian_repositories import childGuardianRepository
from .child_guardian_scope_service import child_in_scope


async def update(child_guardian: ChildGuardian, scope: TerritorialScope | None = None) -> ChildGuardian | None:
    if not await child_in_scope(child_guardian.child_id, scope):
        return None
    return await childGuardianRepository.update(child_guardian)

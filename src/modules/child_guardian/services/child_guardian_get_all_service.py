from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ..domain.child_guardian_domain import ChildGuardian
from ..repositories.child_guardian_repositories import childGuardianRepository


async def get_all(
    child_id: UUID | None, guardian_id: UUID | None, scope: TerritorialScope | None = None
) -> list[ChildGuardian]:
    child_ids = await childService.ids_in_scope(scope)
    if child_ids == []:
        return []
    return await childGuardianRepository.get_all(child_id, guardian_id, child_ids)

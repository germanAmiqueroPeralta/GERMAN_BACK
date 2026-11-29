from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ..domain.child_control_domain import ChildControl
from ..repositories.child_control_repositories import childControlRepository


async def get_all(
    child_id: UUID | None, service_id: UUID | None, status: str | None, scope: TerritorialScope | None = None
) -> list[ChildControl]:
    child_ids = await childService.ids_in_scope(scope)
    if child_ids == []:
        return []
    return await childControlRepository.get_all(child_id, service_id, status, child_ids)

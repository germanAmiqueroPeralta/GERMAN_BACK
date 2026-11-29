from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..repositories.child_control_repositories import childControlRepository
from .child_control_get_by_id_service import get_by_id


async def delete(child_control_id: UUID, scope: TerritorialScope | None = None) -> str:
    if scope is not None and not scope.unrestricted and await get_by_id(child_control_id, scope) is None:
        return "not_found"
    return await childControlRepository.delete(child_control_id)

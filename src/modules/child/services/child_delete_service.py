from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..repositories.child_repositories import childRepository
from .child_scope_service import visible


async def delete(child_id: UUID, scope: TerritorialScope | None = None) -> str:
    if scope is not None and not scope.unrestricted:
        if visible(await childRepository.get_by_id(child_id), scope) is None:
            return "not_found"
    return await childRepository.delete(child_id)

from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_domain import Child
from ..repositories.child_repositories import childRepository
from .child_scope_service import visible


async def get_by_id(child_id: UUID, scope: TerritorialScope | None = None) -> Child | None:
    return visible(await childRepository.get_by_id(child_id), scope)

from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_domain import Child
from ..repositories.child_repositories import childRepository


async def get_all(scope: TerritorialScope | None = None) -> list[Child]:
    facilities = scope.facility_filter if scope is not None else None
    if facilities == []:
        return []
    return await childRepository.get_all(facilities)

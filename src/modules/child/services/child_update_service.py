from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_domain import Child
from ..repositories.child_repositories import childRepository
from .child_scope_service import ensure_facility_in_scope
from .child_validate_service import validate_child, validate_health_facility


async def update(child: Child, current: Child, scope: TerritorialScope | None = None) -> Child | None:
    validate_child(child)

    if child.health_facility_id != current.health_facility_id:
        ensure_facility_in_scope(child.health_facility_id, scope)
        await validate_health_facility(child.health_facility_id)

    return await childRepository.update(child)

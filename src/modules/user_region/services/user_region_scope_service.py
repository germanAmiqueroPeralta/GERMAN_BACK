from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope, build_scope
from ...health_facility.services.health_facilities_service import healthFacilityService
from ...role.services.roles_service import roleService
from ...user.services.users_service import userService


async def scope_of(user_id: UUID) -> TerritorialScope:
    """Alcance territorial del usuario (spec 007): admin ve toda la red; el resto, solo sus micro redes."""
    user = await userService.get_by_id(user_id)

    if user is None or not user.active:
        return TerritorialScope.nothing()

    role = await roleService.get_by_id(user.role_id)
    role_name = role.name if role is not None else None

    if role_name == "admin":
        return TerritorialScope.everything()

    facilities = await healthFacilityService.get_by_regions(list(user.region_ids)) if user.region_ids else []
    return build_scope(role_name, user.region_ids, facilities)

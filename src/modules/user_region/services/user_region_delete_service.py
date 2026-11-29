from uuid import UUID

from ...user.services.user_access_service import ensure_can_manage
from ...user.services.users_service import userService
from ..repositories.user_region_repositories import userRegionRepository


async def delete(user_id: UUID, region_id: UUID, caller_id: UUID | None = None) -> str:
    if caller_id is not None:
        user = await userService.get_by_id(user_id)
        if user is not None:
            # Misma jerarquia que PUT /users.
            await ensure_can_manage(caller_id, user)

    return await userRegionRepository.delete(user_id, region_id)

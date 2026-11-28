from uuid import UUID

from ..repositories.permission_repositories import permissionRepository
from .permission_user_has_service import invalidate_permission_cache


async def delete(permission_id: UUID) -> str:
    result = await permissionRepository.delete(permission_id)
    invalidate_permission_cache()
    return result

from ..domain.permission_domain import Permission
from ..repositories.permission_repositories import permissionRepository
from .permission_user_has_service import invalidate_permission_cache


async def update(permission: Permission) -> Permission | None:
    result = await permissionRepository.update(permission)
    invalidate_permission_cache()
    return result

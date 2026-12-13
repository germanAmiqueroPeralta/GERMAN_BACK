from uuid import UUID

from ..domain.permission_domain import Permission
from ..repositories.permission_repositories import permissionRepository
from .permission_access_service import ensure_can_grant_code, ensure_can_manage_permission
from .permission_user_has_service import invalidate_permission_cache


async def update(caller_id: UUID, permission: Permission, current: Permission) -> Permission | None:
    await ensure_can_manage_permission(caller_id, current)
    if permission.code != current.code:
        await ensure_can_grant_code(caller_id, permission.code)

    result = await permissionRepository.update(permission)
    await invalidate_permission_cache()
    return result

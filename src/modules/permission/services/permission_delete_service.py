from uuid import UUID

from ..repositories.permission_repositories import permissionRepository
from .permission_access_service import ensure_can_manage_permission
from .permission_user_has_service import invalidate_permission_cache


async def delete(caller_id: UUID, permission_id: UUID) -> str:
    """Devuelve 'deleted', 'not_found' o 'in_use' (asignado a algun rol: no se borra en cascada)."""
    current = await permissionRepository.get_by_id(permission_id)

    if current is None:
        return "not_found"

    await ensure_can_manage_permission(caller_id, current)
    result = await permissionRepository.delete(permission_id)
    await invalidate_permission_cache()
    return result

from uuid import UUID

from ....core.security.access_error import AccessDeniedError
from ..domain.permission_catalog import PERMISSIONS
from ..domain.permission_domain import Permission
from ..repositories.permission_repositories import permissionRepository


# Regla "no otorgar lo que no tienes" aplicada al catalogo de permisos, igual que en roles y usuarios
# (role_access_service / user_access_service): solo se edita o borra un permiso que el llamador tiene,
# y no se puede renombrar un permiso a un codigo del catalogo que el llamador no tiene (eso le daria
# ese codigo a todos los roles que ya tienen el permiso renombrado).
async def ensure_can_manage_permission(caller_id: UUID, permission: Permission) -> None:
    _, mine = await permissionRepository.user_access(caller_id)

    if permission.id not in mine:
        raise AccessDeniedError(f"No puedes modificar el permiso '{permission.code}' porque tu no lo tienes")


async def ensure_can_grant_code(caller_id: UUID, code: str) -> None:
    if code not in PERMISSIONS:
        return

    if code not in await permissionRepository.user_codes(caller_id):
        raise AccessDeniedError(f"No puedes otorgar el permiso '{code}' porque tu no lo tienes")

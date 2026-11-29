from uuid import UUID

from asyncpg.exceptions import ForeignKeyViolationError

from ....core.http.error import error
from ....core.http.succes import success
from ....core.http.uuid_param import InvalidUUIDError, parse_uuid
from ....core.security.access_error import AccessDeniedError
from ..services.permissions_service import permissionService

IN_USE_MESSAGE = "No se puede eliminar el permiso porque esta asignado a uno o mas roles: quitalo de esos roles primero"


async def delete_permission_handler(caller_id: UUID, permission_id: str):
    try:
        permission_uuid = parse_uuid(permission_id, "permission_id")
        result = await permissionService.delete(caller_id, permission_uuid)

        if result == "not_found":
            return error(404, "Permiso no encontrado", ValueError(f"permission_id={permission_id}"))

        if result == "in_use":
            return error(409, IN_USE_MESSAGE, ValueError(f"permission_id={permission_id} in use"))

        return success(200, "Permiso eliminado correctamente")

    except InvalidUUIDError as err:
        return error(400, str(err), err)

    except ForeignKeyViolationError as err:
        # Respaldo de la base (role_permission ON DELETE RESTRICT, migracion 014): se asigno a un rol a la vez.
        return error(409, IN_USE_MESSAGE, err)

    except AccessDeniedError as err:
        return error(403, str(err), err)

    except Exception as err:
        return error(500, "Error al eliminar el permiso", err)

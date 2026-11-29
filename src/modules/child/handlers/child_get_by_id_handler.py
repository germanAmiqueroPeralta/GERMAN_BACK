from ....core.http.error import error
from ....core.http.succes import success
from ....core.http.uuid_param import InvalidUUIDError, parse_uuid
from ..services.children_service import childService


async def get_child_by_id_handler(child_id: str, scope=None):
    try:
        child_uuid = parse_uuid(child_id, "child_id")
        child = await childService.get_by_id(child_uuid, scope)

        if child is None:
            return error(404, "Nino no encontrado", ValueError(f"child_id={child_id}"))

        return success(200, "Nino obtenido correctamente", child.to_dict())

    except InvalidUUIDError as err:
        return error(400, str(err), err)

    except Exception as err:
        return error(500, "Error al obtener el nino", err)

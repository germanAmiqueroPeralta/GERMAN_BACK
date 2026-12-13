from typing import Optional

from ....core.http.error import error
from ....core.http.list import list_response
from ....core.http.uuid_param import InvalidUUIDError, parse_uuid
from ..domain.child_control_domain import ControlStatus
from ..services.child_controls_service import childControlService

DEFAULT_PAGE_SIZE = 25


async def get_all_child_controls_handler(
    child_id: str | None,
    service_id: str | None,
    status: Optional[ControlStatus],
    scope=None,
    page: int | None = None,
    size: int | None = None,
):
    try:
        child_uuid = parse_uuid(child_id, "child_id") if child_id is not None else None
        service_uuid = parse_uuid(service_id, "service_id") if service_id is not None else None

        if page is None and size is None:
            child_controls = await childControlService.get_all(child_uuid, service_uuid, status, scope)
            data = [child_control.to_dict() for child_control in child_controls]
            return list_response(200, "Controles obtenidos correctamente", data, {"count": len(data)})

        page = page or 0
        size = size or DEFAULT_PAGE_SIZE
        child_controls, total = await childControlService.get_page(child_uuid, service_uuid, status, page, size, scope)
        data = [child_control.to_dict() for child_control in child_controls]
        meta = {"count": len(data), "total": total, "page": page, "size": size}
        return list_response(200, "Controles obtenidos correctamente", data, meta)

    except InvalidUUIDError as err:
        return error(400, str(err), err)

    except Exception as err:
        return error(500, "Error al obtener los controles", err)

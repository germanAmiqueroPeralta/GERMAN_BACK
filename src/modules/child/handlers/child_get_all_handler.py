from ....core.http.error import error
from ....core.http.list import list_response
from ....core.http.uuid_param import InvalidUUIDError, parse_uuid
from ..services.children_service import childService

DEFAULT_PAGE_SIZE = 25


async def get_all_children_handler(scope=None, page=None, size=None, q=None, facility_id=None):
    """Sin page ni size devuelve el padron completo (selectores de otras pantallas); q y facility_id
    solo se aplican a la respuesta paginada."""
    try:
        if page is None and size is None:
            children = await childService.get_all(scope)
            data = [child.to_dict() for child in children]
            return list_response(200, "Ninos obtenidos correctamente", data, {"count": len(data)})

        page = page or 0
        size = size or DEFAULT_PAGE_SIZE
        facility = parse_uuid(facility_id, "facility_id") if facility_id else None
        children, total = await childService.get_page(page, size, q, facility, scope)
        data = [child.to_dict() for child in children]
        meta = {"count": len(data), "total": total, "page": page, "size": size}
        return list_response(200, "Ninos obtenidos correctamente", data, meta)

    except InvalidUUIDError as err:
        return error(400, str(err), err)

    except Exception as err:
        return error(500, "Error al obtener los ninos", err)

from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ..domain.child_control_domain import ChildControl
from ..repositories.child_control_repositories import childControlRepository


async def get_page(
    child_id: UUID | None,
    service_id: UUID | None,
    status: str | None,
    page: int,
    size: int,
    scope: TerritorialScope | None = None,
) -> tuple[list[ChildControl], int]:
    """Pagina (desde 0) de controles de los ninos del alcance territorial."""
    child_ids = await childService.ids_in_scope(scope)
    if child_ids == []:
        return [], 0
    return await childControlRepository.get_page(child_id, service_id, status, child_ids, size, page * size)

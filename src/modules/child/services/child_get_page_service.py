from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_domain import Child
from ..repositories.child_repositories import childRepository


async def get_page(
    page: int, size: int, q: str | None = None, facility_id: UUID | None = None, scope: TerritorialScope | None = None
) -> tuple[list[Child], int]:
    """Pagina (desde 0) del padron, dentro del alcance territorial."""
    facilities = scope.facility_filter if scope is not None else None
    if facilities == []:
        return [], 0
    return await childRepository.get_page(facilities, (q or "").strip() or None, facility_id, size, page * size)

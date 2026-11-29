from uuid import UUID

from ....core.security.access_error import AccessDeniedError
from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_domain import Child
from ..repositories.child_repositories import childRepository

OUT_OF_SCOPE_FACILITY = "El establecimiento indicado esta fuera de tus micro redes asignadas"


def visible(child: Child | None, scope: TerritorialScope | None) -> Child | None:
    """El nino solo existe para quien lo tiene en su alcance (fuera de alcance = no encontrado)."""
    if child is None or scope is None or scope.allows_facility(child.health_facility_id):
        return child
    return None


def ensure_facility_in_scope(health_facility_id: UUID, scope: TerritorialScope | None) -> None:
    if scope is not None and not scope.allows_facility(health_facility_id):
        raise AccessDeniedError(OUT_OF_SCOPE_FACILITY)


async def ids_in_scope(scope: TerritorialScope | None) -> list[UUID] | None:
    """Ids de los ninos de SICNA (activos o no) del alcance; None = sin filtro (toda la red)."""
    if scope is None or scope.unrestricted:
        return None
    if not scope.facility_ids:
        return []
    return await childRepository.ids_by_facilities(scope.facility_filter)

from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ..domain.child_control_domain import ChildControl
from ..repositories.child_control_repositories import childControlRepository


async def get_by_id(child_control_id: UUID, scope: TerritorialScope | None = None) -> ChildControl | None:
    child_control = await childControlRepository.get_by_id(child_control_id)

    # El control hereda el territorio de su nino: fuera de alcance = no encontrado.
    if child_control is not None and scope is not None and not scope.unrestricted:
        if await childService.get_by_id(child_control.child_id, scope) is None:
            return None

    return child_control

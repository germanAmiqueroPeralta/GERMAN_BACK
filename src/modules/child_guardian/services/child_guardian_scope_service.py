from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService


async def child_in_scope(child_id: UUID, scope: TerritorialScope | None) -> bool:
    """El vinculo hereda el territorio de su nino (spec 007)."""
    if scope is None or scope.unrestricted:
        return True
    return await childService.get_by_id(child_id, scope) is not None

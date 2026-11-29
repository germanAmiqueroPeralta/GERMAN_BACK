from ....core.security.territorial_scope import TerritorialScope
from ..domain.child_control_domain import ChildControl
from ..repositories.child_control_repositories import childControlRepository
from .child_control_validate_service import validate_child_control


async def create(child_control: ChildControl, scope: TerritorialScope | None = None) -> ChildControl:
    await validate_child_control(child_control, is_new=True, facility_changed=True, scope=scope)
    return await childControlRepository.create(child_control)

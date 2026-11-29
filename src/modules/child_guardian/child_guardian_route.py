from fastapi import APIRouter, Depends

from ...core.security.permission_guard import require_permission
from ...core.security.territorial_scope import TerritorialScope
from ...core.security.territorial_scope_guard import territorial_scope
from .handlers.child_guardian_create_handler import ChildGuardianCreateRequest
from .handlers.child_guardian_handlers import childGuardianHandler
from .handlers.child_guardian_update_handler import ChildGuardianUpdateRequest

router = APIRouter(prefix="/child-guardians", tags=["child-guardians"])


@router.post("", dependencies=[Depends(require_permission("child_guardian.post"))])
async def create_child_guardian(body: ChildGuardianCreateRequest, scope: TerritorialScope = Depends(territorial_scope)):
    return await childGuardianHandler.create(body, scope)


@router.get("", dependencies=[Depends(require_permission("child_guardian.get"))])
async def get_all_child_guardians(
    child_id: str | None = None, guardian_id: str | None = None, scope: TerritorialScope = Depends(territorial_scope)
):
    return await childGuardianHandler.get_all(child_id, guardian_id, scope)


@router.get("/{child_id}/{guardian_id}", dependencies=[Depends(require_permission("child_guardian.get"))])
async def get_child_guardian_by_id(child_id: str, guardian_id: str, scope: TerritorialScope = Depends(territorial_scope)):
    return await childGuardianHandler.get_by_id(child_id, guardian_id, scope)


@router.put("/{child_id}/{guardian_id}", dependencies=[Depends(require_permission("child_guardian.put"))])
async def update_child_guardian(
    child_id: str, guardian_id: str, body: ChildGuardianUpdateRequest, scope: TerritorialScope = Depends(territorial_scope)
):
    return await childGuardianHandler.update(child_id, guardian_id, body, scope)


@router.delete("/{child_id}/{guardian_id}", dependencies=[Depends(require_permission("child_guardian.delete"))])
async def delete_child_guardian(child_id: str, guardian_id: str, scope: TerritorialScope = Depends(territorial_scope)):
    return await childGuardianHandler.delete(child_id, guardian_id, scope)

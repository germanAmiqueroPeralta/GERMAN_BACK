from fastapi import APIRouter, Depends, Query, Request

from ...core.security.permission_guard import require_permission
from ...core.security.territorial_scope import TerritorialScope
from ...core.security.territorial_scope_guard import territorial_scope
from .handlers.child_create_handler import ChildCreateRequest
from .handlers.child_handlers import childHandler
from .handlers.child_update_handler import ChildUpdateRequest

router = APIRouter(prefix="/children", tags=["children"])


@router.post("", dependencies=[Depends(require_permission("child.post"))])
async def create_child(request: Request, body: ChildCreateRequest, scope: TerritorialScope = Depends(territorial_scope)):
    return await childHandler.create(request, body, scope)


@router.get("", dependencies=[Depends(require_permission("child.get"))])
async def get_all_children(
    page: int | None = Query(None, ge=0, le=100_000),
    size: int | None = Query(None, ge=1, le=200),
    q: str | None = Query(None, max_length=60),
    facility_id: str | None = None,
    scope: TerritorialScope = Depends(territorial_scope),
):
    return await childHandler.get_all(scope, page, size, q, facility_id)


@router.get("/{child_id}", dependencies=[Depends(require_permission("child.get"))])
async def get_child_by_id(child_id: str, scope: TerritorialScope = Depends(territorial_scope)):
    return await childHandler.get_by_id(child_id, scope)


@router.put("/{child_id}", dependencies=[Depends(require_permission("child.put"))])
async def update_child(child_id: str, body: ChildUpdateRequest, scope: TerritorialScope = Depends(territorial_scope)):
    return await childHandler.update(child_id, body, scope)


@router.delete("/{child_id}", dependencies=[Depends(require_permission("child.delete"))])
async def delete_child(child_id: str, scope: TerritorialScope = Depends(territorial_scope)):
    return await childHandler.delete(child_id, scope)

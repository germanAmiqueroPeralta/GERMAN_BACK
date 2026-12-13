from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from ...core.security.permission_guard import require_permission
from ...core.security.territorial_scope import TerritorialScope
from ...core.security.territorial_scope_guard import territorial_scope
from .domain.child_control_domain import ControlStatus
from .handlers.child_control_create_handler import ChildControlCreateRequest
from .handlers.child_control_handlers import childControlHandler
from .handlers.child_control_update_handler import ChildControlUpdateRequest

router = APIRouter(prefix="/child-controls", tags=["child-controls"])


@router.post("", dependencies=[Depends(require_permission("child_control.post"))])
async def create_child_control(
    request: Request, body: ChildControlCreateRequest, scope: TerritorialScope = Depends(territorial_scope)
):
    return await childControlHandler.create(request, body, scope)


@router.get("", dependencies=[Depends(require_permission("child_control.get"))])
async def get_all_child_controls(
    child_id: str | None = None,
    service_id: str | None = None,
    status: Optional[ControlStatus] = None,
    page: int | None = Query(None, ge=0, le=100_000),
    size: int | None = Query(None, ge=1, le=200),
    scope: TerritorialScope = Depends(territorial_scope),
):
    return await childControlHandler.get_all(child_id, service_id, status, scope, page, size)


@router.get("/{child_control_id}", dependencies=[Depends(require_permission("child_control.get"))])
async def get_child_control_by_id(child_control_id: str, scope: TerritorialScope = Depends(territorial_scope)):
    return await childControlHandler.get_by_id(child_control_id, scope)


@router.put("/{child_control_id}", dependencies=[Depends(require_permission("child_control.put"))])
async def update_child_control(
    child_control_id: str, body: ChildControlUpdateRequest, scope: TerritorialScope = Depends(territorial_scope)
):
    return await childControlHandler.update(child_control_id, body, scope)


@router.delete("/{child_control_id}", dependencies=[Depends(require_permission("child_control.delete"))])
async def delete_child_control(child_control_id: str, scope: TerritorialScope = Depends(territorial_scope)):
    return await childControlHandler.delete(child_control_id, scope)

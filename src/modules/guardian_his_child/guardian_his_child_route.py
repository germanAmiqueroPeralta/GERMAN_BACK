from fastapi import APIRouter, Depends, Request

from ...core.security.permission_guard import require_permission
from ...core.security.territorial_scope import TerritorialScope
from ...core.security.territorial_scope_guard import territorial_scope
from .handlers.guardian_his_child_handlers import (
    GuardianHisChildCreateRequest,
    GuardianHisChildUpdateRequest,
    guardianHisChildHandler,
)

router = APIRouter(prefix="/guardian-his-children", tags=["guardian-his-children"])


@router.post("", dependencies=[Depends(require_permission("guardian_his_child.post"))])
async def create_guardian_his_child(
    request: Request, body: GuardianHisChildCreateRequest, scope: TerritorialScope = Depends(territorial_scope)
):
    return await guardianHisChildHandler.create(request, body, scope)


@router.get("", dependencies=[Depends(require_permission("guardian_his_child.get"))])
async def get_all_guardian_his_children(
    guardian_id: str | None = None, document_number: str | None = None, scope: TerritorialScope = Depends(territorial_scope)
):
    return await guardianHisChildHandler.get_all(guardian_id, document_number, scope)


@router.put("/{guardian_id}/{document_number}", dependencies=[Depends(require_permission("guardian_his_child.put"))])
async def update_guardian_his_child(
    guardian_id: str, document_number: str, body: GuardianHisChildUpdateRequest, scope: TerritorialScope = Depends(territorial_scope)
):
    return await guardianHisChildHandler.update(guardian_id, document_number, body, scope)


@router.delete("/{guardian_id}/{document_number}", dependencies=[Depends(require_permission("guardian_his_child.delete"))])
async def delete_guardian_his_child(
    request: Request, guardian_id: str, document_number: str, scope: TerritorialScope = Depends(territorial_scope)
):
    return await guardianHisChildHandler.delete(guardian_id, document_number, request, scope)

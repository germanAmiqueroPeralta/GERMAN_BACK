from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ...core.security.permission_guard import require_permission
from ...core.security.throttle import throttle
from .handlers import his_population_handlers as population
from .handlers.his_handlers import child_handler, guardian_handler

router = APIRouter(prefix="/his", tags=["his"])


class HisChildLookupRequest(BaseModel):
    document_number: str = Field(min_length=1, max_length=15)


class HisFollowupRequest(BaseModel):
    document_numbers: list[str] = Field(min_length=1, max_length=20)


class HisChildListFilters(BaseModel):
    q: Optional[str] = Field(default=None, max_length=60)
    micro_red: Optional[str] = Field(default=None, max_length=250)
    facility_id: Optional[int] = None
    age: Optional[str] = Field(default=None, max_length=2)
    level: Optional[str] = Field(default=None, max_length=10)
    condition: Optional[str] = Field(default=None, max_length=30)


# ---- Todos los ninos de HIS (paginado) y su exportacion. Van antes de /children/{document_number}. ----

@router.get("/children", dependencies=[Depends(require_permission("his.get")), Depends(throttle("list_his_children", 240, 600))])
async def list_his_children(
    filters: HisChildListFilters = Depends(),
    page: int = Query(0, ge=0),
    size: int = Query(25, ge=1, le=2000),
):
    return await population.list_children_handler(
        filters.q, filters.micro_red, filters.facility_id, filters.age, filters.level, filters.condition, page, size
    )


@router.post("/children/followup", dependencies=[Depends(require_permission("his.get")), Depends(throttle("his_children_followup", 240, 600))])
async def his_children_followup(body: HisFollowupRequest):
    return await population.children_followup_handler(body.document_numbers)


@router.get("/children/export", dependencies=[Depends(require_permission("his.get")), Depends(throttle("export_his_children", 10, 600))])
async def export_his_children(filters: HisChildListFilters = Depends()):
    return await population.export_children_handler(
        filters.q, filters.micro_red, filters.facility_id, filters.age, filters.level, filters.condition
    )


@router.get("/guardians", dependencies=[Depends(require_permission("his.get")), Depends(throttle("list_his_guardians", 240, 600))])
async def list_his_guardians(
    q: Optional[str] = Query(None, max_length=60),
    account: Optional[str] = Query(None, max_length=20),
    page: int = Query(0, ge=0),
    size: int = Query(25, ge=1, le=2000),
):
    return await population.list_guardians_handler(q, account, page, size)


@router.get("/facilities", dependencies=[Depends(require_permission("his.get"))])
async def list_his_facilities():
    return await population.facilities_handler()


# ---- Estadisticas (cobertura calculada periodicamente) y panel ----

@router.get("/stats", dependencies=[Depends(require_permission("his.get"))])
async def his_stats(micro_red: Optional[str] = Query(None, max_length=250), facility_id: Optional[int] = None, package_id: Optional[UUID] = None):
    return await population.stats_handler(micro_red, facility_id, package_id)


@router.get("/summary", dependencies=[Depends(require_permission("his.get"))])
async def his_summary():
    return await population.summary_handler()


@router.get("/coverage", dependencies=[Depends(require_permission("his.get"))])
async def his_coverage_status():
    return await population.coverage_status_handler()


@router.post("/territory/sync", dependencies=[Depends(require_permission("region.post")), Depends(require_permission("health_facility.post")), Depends(throttle("sync_his_territory", 5, 600))])
async def his_territory_sync():
    return await population.territory_sync_handler()


@router.post("/coverage/refresh", dependencies=[Depends(require_permission("his.get")), Depends(throttle("refresh_his_coverage", 3, 600))])
async def his_coverage_refresh():
    return await population.coverage_refresh_handler()


@router.post("/children/lookup", dependencies=[Depends(require_permission("his.get")), Depends(throttle("lookup_his_child", 60, 600))])
async def lookup_his_child(body: HisChildLookupRequest):
    return await child_handler(body.document_number)


@router.get("/children/{document_number}", dependencies=[Depends(require_permission("his.get")), Depends(throttle("get_his_child", 60, 600))])
async def get_his_child(document_number: str):
    return await child_handler(document_number)


@router.get("/guardians/{guardian_id}", dependencies=[Depends(require_permission("his.get")), Depends(throttle("get_his_children_of_guardian", 60, 600))])
async def get_his_children_of_guardian(guardian_id: str):
    return await guardian_handler(guardian_id)

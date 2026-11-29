import time
from uuid import UUID

from ....core.db.sqlserver import SqlServerUnavailableError
from ....core.logger.logger import logger

from ...care_package.services.care_packages_service import carePackageService
from ...care_service.services.care_services_service import careServiceService
from ...child_control.services.child_controls_service import childControlService
from ...health_facility.services.health_facilities_service import healthFacilityService
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from ...guardian_his_child.services.guardian_his_children_service import guardianHisChildService
from ...his.services.his_service import hisService
from ..repositories.portal_repositories import portalRepository
from .portal_access_service import get_guardian

# Buscar en HIS hijos nuevos del padre cuesta una consulta a SQL Server: se hace como maximo una vez
# cada SYNC_EVERY_SECONDS por padre (al registrarse o vincular un hijo se sigue sincronizando al instante).
SYNC_EVERY_SECONDS = 10 * 60
MAX_TRACKED_GUARDIANS = 10000
_last_sync: dict[UUID, float] = {}


async def sync_from_his_if_due(guardian) -> None:
    now = time.monotonic()
    last = _last_sync.get(guardian.id)
    if last is not None and now - last < SYNC_EVERY_SECONDS:
        return
    if len(_last_sync) >= MAX_TRACKED_GUARDIANS:
        _last_sync.clear()
    _last_sync[guardian.id] = now
    await safe_sync_from_his(guardian, requested_by=guardian.user_id)


async def overview(user_id: UUID) -> dict:
    guardian = await get_guardian(user_id)
    # Hijos que HIS haya registrado despues (si ya demostro ser el padre): aparecen solos.
    await sync_from_his_if_due(guardian)
    children = await portalRepository.get_children_of_guardian(guardian.id)

    controls = []
    for child, _ in children:
        controls += await childControlService.get_all(child.id, None, None)

    facility_ids = {child.health_facility_id for child, _ in children} | {
        control.health_facility_id for control in controls if control.health_facility_id
    }
    facilities = [f for f in await healthFacilityService.get_all(None) if f.id in facility_ids]

    known_dnis = {child.dni for child, _ in children if child.dni}
    all_his_links = await guardianHisChildService.get_all(guardian.id, None)
    his_links = [
        link.to_dict() for link in all_his_links if link.verified and link.document_number not in known_dnis
    ]
    pending_links = [
        {"source": "his", "identifier": f"****{link.document_number[-4:]}", "relationship": link.relationship,
         "requested_at": link.created_at.isoformat() if link.created_at else None}
        for link in all_his_links
        if not link.verified
    ] + [
        {"source": "sicna", "identifier": f"****{(child.padron_code or child.dni or '')[-4:]}",
         "relationship": relationship, "requested_at": requested_at.isoformat() if requested_at else None}
        for child, relationship, requested_at in await portalRepository.get_pending_children_of_guardian(guardian.id)
    ]
    his = {"children": [], "controls": []}
    his_error = None
    try:
        his = await hisService.followup(his_links)
    except SqlServerUnavailableError as err:
        his_error = str(err)
    except Exception as err:
        logger.error(f"No se pudo consultar HIS-MINSA: {err}")
        his_error = "No se pudo consultar a los ninos registrados en HIS-MINSA (SQL Server)"

    return {
        "guardian": guardian.to_dict(),
        "children": [{**child.to_dict(), "source": "sicna", "relationship": relationship} for child, relationship in children]
        + his["children"],
        "controls": [{**control.to_dict(), "source": "sicna"} for control in controls] + his["controls"],
        "his_error": his_error,
        "pending_links": pending_links,
        "packages": [package.to_dict() for package in await carePackageService.get_all()],
        "services": [service.to_dict() for service in await careServiceService.get_all(None)],
        "facilities": [facility.to_dict() for facility in facilities],
    }

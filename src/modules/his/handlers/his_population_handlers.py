from datetime import date
from typing import Optional
from uuid import UUID

from ....core.db.sqlserver import SqlServerUnavailableError
from ....core.http.error import error
from ....core.http.succes import success
from ..repositories import his_coverage_repository as coverage_repo
from ..services import his_coverage_service as coverage_service
from ..services.his_service import hisService
from ..services.his_territory_service import sync_territory
from ..services import his_population_service as population_service
from ..services.his_population_service import ACCOUNT_FILTERS, AGE_BANDS, CONDITIONS, LEVELS, ListQuery


def _query(q, micro_red, facility_id, age, level, condition) -> ListQuery:
    if age and age not in AGE_BANDS:
        raise ValueError("Edad no valida")
    if level and level not in LEVELS:
        raise ValueError("Estado no valido")
    if condition and condition not in CONDITIONS:
        raise ValueError("Condicion no valida")
    return ListQuery(
        q=(q or "").strip()[:60] or None, micro_red=(micro_red or "").strip() or None, facility_id=facility_id,
        age=age or None, level=level or None, condition=condition or None,
    )


async def list_children_handler(q, micro_red, facility_id, age, level, condition, page: int, size: int, scope=None):
    try:
        data = await population_service.list_children(_query(q, micro_red, facility_id, age, level, condition), page, size, scope)
        return success(200, "Ninos de HIS-MINSA obtenidos correctamente", data)
    except ValueError as err:
        return error(400, str(err), err)
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except Exception as err:
        return error(500, "Error al listar los ninos de HIS-MINSA", err)


async def export_children_handler(q, micro_red, facility_id, age, level, condition, scope=None):
    try:
        data = await population_service.export_children(_query(q, micro_red, facility_id, age, level, condition), scope)
        return success(200, f"{data['rows']} ninos exportados", data)
    except ValueError as err:
        return error(400, str(err), err)
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except Exception as err:
        return error(500, "Error al exportar los ninos de HIS-MINSA", err)


async def facilities_handler(scope=None):
    try:
        return success(200, "Establecimientos de HIS-MINSA", await population_service.facilities(scope))
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except Exception as err:
        return error(500, "Error al obtener los establecimientos de HIS-MINSA", err)


async def stats_handler(micro_red: Optional[str], facility_id: Optional[int], package_id: Optional[UUID], scope=None):
    try:
        # Alcance territorial (spec 007): sin establecimientos HIS se filtra por [] y todo suma 0.
        facility_ids = population_service.his_facilities(scope)
        data = await coverage_repo.get_stats((micro_red or "").strip() or None, facility_id, package_id, facility_ids)
        data["status"] = await coverage_service.status()
        return success(200, "Estadisticas de HIS-MINSA", data)
    except Exception as err:
        return error(500, "Error al obtener las estadisticas", err)


async def summary_handler(scope=None):
    try:
        facility_ids = population_service.his_facilities(scope)
        data = await coverage_repo.get_summary(date.today(), facility_ids)
        data["status"] = await coverage_service.status()
        try:
            # Las atenciones por mes son de toda la red (no se filtran por establecimiento): solo para el admin.
            data["attentions_by_month"] = await population_service.attentions_by_month() if facility_ids is None else {}
            data["his_error"] = None
        except SqlServerUnavailableError as err:
            data["attentions_by_month"] = {}
            data["his_error"] = str(err)
        return success(200, "Resumen de HIS-MINSA", data)
    except Exception as err:
        return error(500, "Error al obtener el resumen", err)


async def coverage_status_handler():
    try:
        return success(200, "Estado del calculo de cobertura", await coverage_service.status())
    except Exception as err:
        return error(500, "Error al consultar el calculo de cobertura", err)


async def coverage_refresh_handler():
    try:
        result = await coverage_service.refresh()
        return success(200, f"Cobertura recalculada: {result['children']} ninos en {result['seconds']} s", result)
    except coverage_service.CoverageRunningError as err:
        return error(409, str(err), err)
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except Exception as err:
        return error(500, "Error al recalcular la cobertura", err)


async def list_guardians_handler(q: Optional[str], account: Optional[str], page: int, size: int, scope=None):
    try:
        if account and account not in ACCOUNT_FILTERS:
            return error(400, "Filtro de cuenta no valido", ValueError(account))
        data = await population_service.list_guardians((q or "").strip()[:60] or None, account or None, page, size, scope)
        return success(200, "Padres de HIS-MINSA obtenidos correctamente", data)
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except Exception as err:
        return error(500, "Error al listar los padres de HIS-MINSA", err)


async def children_followup_handler(document_numbers: list[str], scope=None):
    """Seguimiento (prestaciones cumplidas) de varios ninos de HIS a la vez: los hijos de un padre."""
    try:
        documents = sorted({d.strip() for d in document_numbers if d.strip().isdigit() and len(d.strip()) == 8})
        # Alcance territorial (spec 007): se omiten los ninos de establecimientos ajenos.
        documents = await hisService.filter_documents(documents, scope)
        if not documents:
            return success(200, "Sin ninos", {"children": [], "controls": []})
        data = await hisService.followup([{"document_number": d} for d in documents])
        return success(200, "Seguimiento de HIS-MINSA", {"children": data["children"], "controls": data["controls"]})
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except Exception as err:
        return error(500, "Error al consultar HIS-MINSA", err)


async def territory_sync_handler():
    try:
        stats = await sync_territory()
        created = stats["regions_created"] + stats["facilities_created"]
        updated = stats["regions_updated"] + stats["facilities_updated"]
        deactivated = stats["regions_deactivated"] + stats["facilities_deactivated"]
        return success(
            200,
            f"Territorio sincronizado con HIS-MINSA: {created} nuevos, {updated} actualizados, {deactivated} desactivados",
            stats,
        )
    except SqlServerUnavailableError as err:
        return error(503, str(err), err)
    except RuntimeError as err:
        return error(409, str(err), err)
    except Exception as err:
        return error(500, "Error al sincronizar el territorio con HIS-MINSA", err)

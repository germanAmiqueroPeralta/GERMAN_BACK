"""Calculo periodico de la cobertura CRED de todos los ninos de HIS.

Lee de HIS (solo lectura) a los ninos de 0 a 11 anos y sus atenciones, les aplica las mismas reglas
que la ficha del nino (assign_services) y el mismo criterio que el panel (una prestacion "le toca"
cuando el nino alcanzo su edad minima; vencida si ya paso la maxima sin cumplirse), y guarda en
Postgres solo los conteos. Estadisticas y la lista de ninos leen de ahi, al instante.
"""

import asyncio
import math
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from uuid import UUID

from ....core.config.config import config
from ....core.logger.logger import logger
from ...care_package.services.care_packages_service import carePackageService
from ...care_service.services.care_services_service import careServiceService
from ..domain.his_domain import DOCUMENT_TYPES, HisAttention, as_date, birth_condition, clean
from ..repositories import his_coverage_repository as coverage_repo
from ..repositories import his_population_repository as population_repo
from ..repositories.his_repositories import hisRepository
from .his_followup_service import assign_services, index_rules
from .his_territory_service import sync_territory

BATCH = 2000  # ninos por tanda de atenciones


class CoverageRunningError(Exception):
    pass


def level_of(done: int, due: int) -> tuple[int, str]:
    if not due:
        return 0, "pending"
    value = math.floor(done * 100 / due + 0.5)  # igual que Math.round del front
    return value, "ok" if value >= 80 else "late" if value >= 50 else "critical"


def _group_patients(rows: list[dict]) -> list[dict]:
    """Un nino por documento (el registro modificado mas recientemente), con todos sus Id_Paciente."""
    by_document: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_document[row["Numero_Documento_Paciente"].strip()].append(row)

    children = []
    for document, group in by_document.items():
        group.sort(key=lambda r: r["Fecha_Modificacion"] or datetime.min, reverse=True)
        first = group[0]
        gender = clean(first["Id_Genero"])
        children.append({
            "document_number": document,
            "document_type": DOCUMENT_TYPES.get(first["Id_Tipo_Documento_Paciente"], "OTRO"),
            "birth_date": as_date(first["Fecha_Nacimiento_Paciente"]),
            "gender": gender if gender in ("M", "F") else None,
            "facility_id": first["Id_Establecimiento"],
            "facility_name": clean(first["Nombre_Establecimiento"]),
            "micro_red": clean(first["MicroRed"]),
            "red": clean(first["Red"]),
            "patient_ids": [r["Id_Paciente"] for r in group],
        })
    return children


async def compute(today: date) -> tuple[list[tuple], list[tuple], list[tuple], int]:
    rules_by_code = index_rules(await hisRepository.get_rules())
    services = {s.id: s for s in await careServiceService.get_all(None)}
    packages = {p.id: p for p in await carePackageService.get_all()}
    active_services = [s for s in services.values() if s.active and packages.get(s.package_id) and packages[s.package_id].active]

    children = _group_patients(await population_repo.get_scope_patients(today))
    child_rows: list[tuple] = []
    package_rows: list[tuple] = []
    service_totals: dict[tuple[int, UUID], list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    total_attentions = 0

    for start in range(0, len(children), BATCH):
        batch = children[start:start + BATCH]
        owner = {pid: child["document_number"] for child in batch for pid in child["patient_ids"]}
        by_document: dict[str, list[HisAttention]] = defaultdict(list)
        for attention in await population_repo.get_light_attentions(list(owner)):
            by_document[owner[attention.patient_id]].append(attention)

        for child in batch:
            attentions = by_document.get(child["document_number"], [])
            total_attentions += len(attentions)
            condition = birth_condition(attentions)
            assigned = assign_services(child["birth_date"], attentions, rules_by_code, services, packages, condition)
            age = (today - child["birth_date"]).days
            facility = child["facility_id"] or 0

            per_package: dict[UUID, list[int]] = defaultdict(lambda: [0, 0, 0])
            for service in active_services:
                package = packages[service.package_id]
                if package.at_risk_newborn_only and condition == "none":
                    continue
                if service.id in assigned:
                    state = "done"
                elif age >= service.min_age_days:
                    state = "overdue" if age > service.max_age_days else "due"
                else:
                    continue
                tally = per_package[package.id]
                tally[0] += 1
                tally[1] += state == "done"
                tally[2] += state == "overdue"
                totals = service_totals[(facility, service.id)]
                totals[0] += 1
                totals[1] += 1
                totals[2] += state == "done"
                totals[3] += state == "overdue"

            due = sum(t[0] for t in per_package.values())
            done = sum(t[1] for t in per_package.values())
            overdue = sum(t[2] for t in per_package.values())
            value, level = level_of(done, due)
            child_rows.append((
                child["document_number"], child["document_type"], child["birth_date"], child["gender"], condition,
                child["facility_id"], child["facility_name"], child["micro_red"], child["red"], len(attentions),
                max((a.attention_date for a in attentions), default=None), due, done, overdue, value, level,
            ))
            package_rows += [(child["document_number"], pid, t[0], t[1], t[2]) for pid, t in per_package.items()]

    service_rows = [(facility, sid, t[0], t[1], t[2], t[3]) for (facility, sid), t in service_totals.items()]
    return child_rows, package_rows, service_rows, total_attentions


async def refresh() -> dict:
    """Recalcula la cobertura de todos los ninos de HIS. Lanza CoverageRunningError si ya hay un calculo en curso."""
    if not config.mssql_user:
        raise RuntimeError("HIS-MINSA (SQL Server) no esta configurado")

    source = f"{config.mssql_host}/{config.mssql_db}"
    run_id = await coverage_repo.start_run(source)
    if run_id is None:
        raise CoverageRunningError("Ya se esta calculando la cobertura; espera a que termine")

    started = time.monotonic()
    try:
        children, packages, services, attentions = await compute(date.today())
        await coverage_repo.replace_snapshot(children, packages, services)
    except Exception as err:
        await coverage_repo.finish_run(run_id, "error", error=str(err))
        logger.error(f"Calculo de cobertura HIS fallo: {err}")
        raise

    await coverage_repo.finish_run(run_id, "ok", len(children), attentions)
    seconds = round(time.monotonic() - started, 1)
    logger.info(f"Cobertura HIS calculada: {len(children)} ninos, {attentions} atenciones, {seconds} s ({source})")
    return {"children": len(children), "attentions": attentions, "seconds": seconds}


async def status() -> dict:
    runs = await coverage_repo.get_last_runs()
    return {
        "last": coverage_repo.serialize_run(runs["last"]),
        "last_ok": coverage_repo.serialize_run(runs["last_ok"]),
        "interval_hours": config.his_coverage_hours,
    }


def _is_stale(last_ok: dict | None) -> bool:
    if not last_ok or not last_ok.get("finished_at"):
        return True
    if last_ok.get("source") != f"{config.mssql_host}/{config.mssql_db}":
        return True  # se cambio de BD de HIS (p. ej. BDHIS_PRUEBA -> BDHIS_MINSA)
    age_hours = (datetime.now(timezone.utc) - last_ok["finished_at"]).total_seconds() / 3600
    return age_hours >= config.his_coverage_hours


async def coverage_loop() -> None:
    """Tarea de fondo: recalcula al arrancar si el ultimo calculo es viejo, y luego cada HIS_COVERAGE_HOURS."""
    if not config.mssql_user or config.his_coverage_hours <= 0:
        return
    await asyncio.sleep(10)  # deja arrancar al servidor primero
    while True:
        try:
            if _is_stale((await coverage_repo.get_last_runs())["last_ok"]):
                # Primero el territorio (micro redes y establecimientos nuevos de HIS), luego la cobertura.
                try:
                    await sync_territory()
                except Exception as err:
                    logger.error(f"No se pudo sincronizar el territorio con HIS: {err}")
                await refresh()
        except CoverageRunningError:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as err:
            logger.error(f"No se pudo recalcular la cobertura HIS: {err}")
        await asyncio.sleep(15 * 60)  # revisa cada 15 minutos si ya toca

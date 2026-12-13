"""Lista de todos los ninos de HIS (paginada, con filtros), su exportacion y los conteos para el panel."""

import csv
import hashlib
import io
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from ....core.cache import shared_cache
from ....core.security.territorial_scope import TerritorialScope
from ..domain.his_domain import DOCUMENT_TYPES, as_date, clean, csv_cell, relationship_label
from ..repositories import his_coverage_repository as coverage_repo
from ..repositories import his_population_repository as population_repo
from ..repositories.his_guardians_repository import get_children_of_guardian_ids, has_guardian_tables, list_his_guardians
from .his_guardians_service import guardians_of

AGE_BANDS = {"0": (0, 364), "1": (365, 729), "2": (730, 1094), "3": (1095, 1459), "4": (1460, 1824), "5": (1825, 4380)}
LEVELS = ("ok", "late", "critical", "pending")
CONDITIONS = ("none", "premature", "low_weight", "premature_low_weight", "risk")
MAX_PAGE = 2000
EXPORT_PAGE = 1000
EXPORT_MAX = 200_000


@dataclass
class ListQuery:
    q: Optional[str] = None
    micro_red: Optional[str] = None
    facility_id: Optional[int] = None
    age: Optional[str] = None
    level: Optional[str] = None
    condition: Optional[str] = None


def _birth_range(age: Optional[str], today: date) -> tuple[Optional[date], Optional[date]]:
    if not age or age not in AGE_BANDS:
        return None, None
    min_days, max_days = AGE_BANDS[age]
    return today - timedelta(days=max_days), today - timedelta(days=min_days)


def _row(document: str, his: Optional[dict], coverage: Optional[dict], parents: list, links: list) -> dict:
    his = his or {}
    names = clean(his.get("Nombres_Paciente"))
    last = " ".join(p for p in (clean(his.get("Apellido_Paterno_Paciente")), clean(his.get("Apellido_Materno_Paciente"))) if p)
    gender = clean(his.get("Id_Genero"))
    birth = as_date(his.get("Fecha_Nacimiento_Paciente"))
    return {
        "document_number": document,
        "document_type": DOCUMENT_TYPES.get(his.get("Id_Tipo_Documento_Paciente"), "OTRO"),
        "first_names": names,
        "last_names": last or None,
        "birth_date": birth.isoformat() if birth else None,
        "gender": gender if gender in ("M", "F") else None,
        "facility_id": his.get("Id_Establecimiento"),
        "facility_name": clean(his.get("Nombre_Establecimiento")),
        "micro_red": clean(his.get("MicroRed")),
        "coverage": {
            "birth_condition": coverage["birth_condition"],
            "attentions": coverage["attentions"],
            "last_attention": coverage["last_attention"].isoformat() if coverage["last_attention"] else None,
            "due": coverage["due"],
            "done": coverage["done"],
            "overdue": coverage["overdue"],
            "value": coverage["coverage"],
            "level": coverage["level"],
        } if coverage else None,
        "his_guardians": [{"full_name": g.full_name, "relationship": g.relationship, "document_number": g.document_number} for g in parents],
        "linked": links,
    }


async def _enrich(documents: list[str], his_rows: Optional[dict] = None) -> list[dict]:
    his_rows = his_rows if his_rows is not None else await population_repo.get_children_by_documents(documents)
    coverage = await coverage_repo.get_children_coverage(documents)
    parents = await guardians_of(documents)
    links = await coverage_repo.get_program_links(documents)
    return [_row(d, his_rows.get(d), coverage.get(d), parents.get(d, []), links.get(d, [])) for d in documents]


def his_facilities(scope: Optional[TerritorialScope]) -> Optional[list[int]]:
    """Establecimientos de HIS del alcance territorial (spec 007); None = toda la red."""
    return scope.his_facility_filter if scope is not None else None


async def list_children(query: ListQuery, page: int, size: int, scope: Optional[TerritorialScope] = None) -> dict:
    today = date.today()
    size = max(1, min(size, MAX_PAGE))
    page = max(0, page)
    facility_ids = his_facilities(scope)
    if facility_ids is not None and (not facility_ids or (query.facility_id is not None and query.facility_id not in facility_ids)):
        # Sin establecimientos de HIS en el alcance (o filtro por uno ajeno): no se consulta HIS.
        return {"children": [], "total": 0, "page": page, "size": size, "order": "name"}
    min_birth, max_birth = _birth_range(query.age, today)
    filters = population_repo.ChildFilters(
        q=query.q, micro_red=query.micro_red, facility_id=query.facility_id, min_birth=min_birth, max_birth=max_birth,
        facility_ids=facility_ids,
    )

    if query.level or query.condition:
        # El estado y la condicion vienen del calculo de cobertura (Postgres); HIS aporta la busqueda y los nombres.
        documents = await population_repo.search_documents(filters, today) if (query.q or "").strip() else None
        page_docs, total = await coverage_repo.list_by_coverage(
            query.level, query.condition, query.micro_red, query.facility_id, min_birth, max_birth, documents,
            page * size, size, facility_ids,
        )
        rows = await _enrich(page_docs)
        order = "coverage"
    else:
        his_rows, total = await population_repo.list_children(filters, today, page * size, size)
        page_docs = [r["Numero_Documento_Paciente"].strip() for r in his_rows]
        rows = await _enrich(page_docs, {r["Numero_Documento_Paciente"].strip(): r for r in his_rows})
        order = "name"

    return {"children": rows, "total": total, "page": page, "size": size, "order": order}


async def export_children(query: ListQuery, scope: Optional[TerritorialScope] = None) -> dict:
    """CSV (separado por ; y con BOM, para que Excel lo abra con tildes) de todos los ninos del filtro."""
    out = io.StringIO()
    out.write("﻿")
    writer = csv.writer(out, delimiter=";")
    writer.writerow([
        "Tipo doc", "Documento", "Nombres", "Apellidos", "Nacimiento", "Sexo", "Establecimiento", "Micro red",
        "Condicion al nacer", "Atenciones", "Ultima atencion", "Prestaciones exigibles", "Cumplidas", "Vencidas",
        "Cumplimiento %", "Estado", "Responsables segun HIS", "Padres en SICNA",
    ])
    level_names = {"ok": "Al dia", "late": "Con retraso", "critical": "Critico", "pending": "Sin prestaciones aun"}
    exported = 0
    page = 0
    while exported < EXPORT_MAX:
        data = await list_children(query, page, EXPORT_PAGE, scope)
        for r in data["children"]:
            cov = r["coverage"] or {}
            writer.writerow([csv_cell(value) for value in [
                r["document_type"], r["document_number"], r["first_names"] or "", r["last_names"] or "", r["birth_date"] or "",
                r["gender"] or "", r["facility_name"] or "", r["micro_red"] or "", cov.get("birth_condition", ""),
                cov.get("attentions", ""), cov.get("last_attention") or "", cov.get("due", ""), cov.get("done", ""),
                cov.get("overdue", ""), cov.get("value", ""), level_names.get(cov.get("level"), ""),
                " | ".join(f"{g['relationship']}: {g['full_name']} ({g['document_number']})" for g in r["his_guardians"]),
                " | ".join(f"{l['relationship']}: {l['full_name']}" for l in r["linked"]),
            ]])
        exported += len(data["children"])
        if len(data["children"]) < EXPORT_PAGE:
            break
        page += 1
    return {"filename": f"ninos_his_{date.today().isoformat()}.csv", "content": out.getvalue(), "rows": exported}


FACILITIES_CACHE_SECONDS = 300


async def facilities(scope: Optional[TerritorialScope] = None) -> list[dict]:
    facility_ids = his_facilities(scope)
    if facility_ids == []:
        return []
    if shared_cache.available():
        # Lista de establecimientos con su conteo de ninos: cambia como mucho una vez al dia (calculo de
        # cobertura) y se pide en cada carga de filtros. Clave por alcance territorial.
        ids = "all" if facility_ids is None else hashlib.sha256(",".join(map(str, sorted(facility_ids))).encode()).hexdigest()[:24]
        try:
            return await shared_cache.read_through(
                f"his:facilities:{ids}", FACILITIES_CACHE_SECONDS, lambda: _load_facilities(facility_ids)
            )
        except shared_cache.RedisUnavailable:
            pass
    return await _load_facilities(facility_ids)


async def _load_facilities(facility_ids: Optional[list[int]]) -> list[dict]:
    rows = await coverage_repo.get_facilities(facility_ids)
    if rows:
        return rows
    return [
        {"id": r["Id_Establecimiento"] or 0, "name": clean(r["Nombre_Establecimiento"]), "micro_red": clean(r["MicroRed"]), "children": r["children"]}
        for r in await population_repo.get_scope_facilities(date.today(), facility_ids)
    ]


_month_cache: dict[str, tuple[float, dict]] = {}
MONTH_CACHE_SECONDS = 600


async def _load_attentions_by_month() -> dict:
    years: dict[str, list[int]] = {}
    for row in await population_repo.get_attentions_by_month(date.today()):
        years.setdefault(str(row["anio"]), [0] * 12)[row["mes"] - 1] = row["total"]
    return years


async def attentions_by_month() -> dict:
    """{ "2026": [ene, feb, ...] } en vivo desde HIS, con 10 minutos de cache (la consulta recorre muchas filas).
    Con Redis la cache la comparten todos los servidores: HIS recibe una consulta cada 10 min, no una por proceso."""
    if shared_cache.available():
        try:
            return await shared_cache.read_through(
                f"his:attentions-by-month:{date.today().isoformat()}", MONTH_CACHE_SECONDS, _load_attentions_by_month
            )
        except shared_cache.RedisUnavailable:
            pass
    cached = _month_cache.get("all")
    if cached and time.monotonic() - cached[0] < MONTH_CACHE_SECONDS:
        return cached[1]
    years = await _load_attentions_by_month()
    _month_cache["all"] = (time.monotonic(), years)
    return years


# ---------- Todos los padres de HIS, con su estado en SICNA ----------

ACCOUNT_FILTERS = ("con_cuenta", "sin_cuenta")


async def list_guardians(
    q: Optional[str], account: Optional[str], page: int, size: int, scope: Optional[TerritorialScope] = None
) -> dict:
    """Padres de HIS (MAESTRO_APODERADO) paginados, con sus hijos y si ya tienen cuenta en SICNA.
    `account`: con_cuenta = entran al portal; sin_cuenta = no registrados o registrados sin usuario.
    `scope`: solo padres con algun hijo en los establecimientos del alcance territorial."""
    size = max(1, min(size, MAX_PAGE))
    page = max(0, page)
    facility_ids = his_facilities(scope)
    if facility_ids == []:
        return {"available": True, "guardians": [], "total": 0, "page": page, "size": size}
    if not await has_guardian_tables():
        return {"available": False, "guardians": [], "total": 0, "page": page, "size": size}

    program = await coverage_repo.get_program_guardians()
    with_account = {dni for dni, g in program.items() if g["has_account"]}
    registered = with_account if account in ACCOUNT_FILTERS else None
    rows, total = await list_his_guardians(q, registered, account == "con_cuenta", page * size, size, facility_ids)
    children = await get_children_of_guardian_ids([r["Id_Apoderado"] for r in rows])

    result = []
    for row in rows:
        dni = clean(row["Numero_Documento"]) or ""
        names = (clean(row["Nombres"]), clean(row["Apellido_Paterno"]), clean(row["Apellido_Materno"]))
        in_program = program.get(dni)
        result.append({
            "document_number": dni,
            "full_name": " ".join(p for p in names if p),
            "phone": clean(row["Telefono"]),
            "email": clean(row["Correo"]),
            "status": "account" if in_program and in_program["has_account"] else "registered" if in_program else "unregistered",
            "guardian_id": in_program["id"] if in_program else None,
            "children": [
                {
                    "document_number": clean(c["Numero_Documento_Paciente"]),
                    "document_type": DOCUMENT_TYPES.get(c["Id_Tipo_Documento_Paciente"], "OTRO"),
                    "name": " ".join(p for p in (clean(c["Nombres_Paciente"]), clean(c["Apellido_Paterno_Paciente"])) if p) or None,
                    "birth_date": as_date(c["Fecha_Nacimiento_Paciente"]).isoformat() if c["Fecha_Nacimiento_Paciente"] else None,
                    "relationship": relationship_label(c["Parentesco"]),
                }
                for c in children.get(row["Id_Apoderado"], [])
            ],
        })
    return {"available": True, "guardians": result, "total": total, "page": page, "size": size}

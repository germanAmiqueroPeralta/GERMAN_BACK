"""Consultas de HIS sobre muchos ninos a la vez: el calculo de cobertura, la lista paginada y los conteos.

Ninos "del programa" = pacientes con DNI o CNV de 8 digitos y menos de 12 anos (el ultimo paquete
CRED llega a los 11 anos).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from ....core.db.sqlserver import placeholders, sqlserver_fetch
from ..domain.his_domain import HisAttention, as_date, clean
from .his_guardians_repository import has_guardian_tables

MAX_AGE_DAYS = 4380  # 12 anos
CHUNK = 1000  # SQL Server admite ~2100 parametros por consulta


def scope_birth_dates(today: date) -> tuple[date, date]:
    return today - timedelta(days=MAX_AGE_DAYS), today


SCOPE_WHERE = """
    p.Id_Tipo_Documento_Paciente IN (1, 6)
    AND p.Fecha_Nacimiento_Paciente BETWEEN %s AND %s
    AND LEN(LTRIM(RTRIM(p.Numero_Documento_Paciente))) = 8
"""


# ---------- Calculo de cobertura ----------

async def get_scope_patients(today: date) -> list[dict]:
    """Todos los pacientes del alcance (una fila por Id_Paciente), con su establecimiento."""
    return await sqlserver_fetch(
        f"""
        SELECT p.Id_Paciente, p.Numero_Documento_Paciente, p.Id_Tipo_Documento_Paciente, p.Fecha_Nacimiento_Paciente,
               p.Id_Genero, p.Id_Establecimiento, p.Fecha_Modificacion,
               e.Nombre_Establecimiento, e.MicroRed, e.Red
        FROM dbo.MAESTRO_PACIENTE p
        LEFT JOIN dbo.MAESTRO_HIS_ESTABLECIMIENTO e ON e.Id_Establecimiento = p.Id_Establecimiento
        WHERE {SCOPE_WHERE}
        """,
        scope_birth_dates(today),
    )


async def get_light_attentions(patient_ids: list[str]) -> list[HisAttention]:
    """Atenciones con solo lo necesario para asignarlas a prestaciones (sin descripciones)."""
    attentions: list[HisAttention] = []
    for start in range(0, len(patient_ids), CHUNK):
        chunk = patient_ids[start:start + CHUNK]
        rows = await sqlserver_fetch(
            f"""
            SELECT n.Id_Paciente, n.Fecha_Atencion, n.Codigo_Item, n.Id_Dosis, n.Valor_Lab, n.Id_Correlativo_Item
            FROM dbo.NOMINAL_TRAMA_NUEVO n
            WHERE n.Id_Paciente IN ({placeholders(len(chunk))}) AND n.Fecha_Atencion IS NOT NULL
            """,
            tuple(chunk),
        )
        rows.sort(key=lambda r: (r["Fecha_Atencion"], r["Id_Correlativo_Item"] or 0))
        attentions += [
            HisAttention(
                patient_id=row["Id_Paciente"], attention_date=as_date(row["Fecha_Atencion"]), code=clean(row["Codigo_Item"]) or "",
                description=None, dose_id=row["Id_Dosis"], dose=None, lab_value=clean(row["Valor_Lab"]), batch=None, page=None,
                record=None, weight=None, height=None, hemoglobin=None, facility_name=None,
            )
            for row in rows
        ]
    return attentions


# ---------- Lista de ninos ----------

@dataclass
class ChildFilters:
    q: Optional[str] = None
    micro_red: Optional[str] = None
    facility_id: Optional[int] = None
    min_birth: Optional[date] = None
    max_birth: Optional[date] = None
    documents: Optional[list[str]] = None  # restringe a estos documentos (los da la cobertura)
    facility_ids: Optional[list[int]] = None  # alcance territorial (Id_Establecimiento); None = toda la red


def _facility_clause(facility_ids: list[int], column: str = "p.Id_Establecimiento") -> tuple[str, list]:
    ids = [int(f) for f in facility_ids] or [-1]
    return f"{column} IN ({placeholders(len(ids))})", ids


async def _where(filters: ChildFilters, today: date) -> tuple[str, list]:
    clauses = [SCOPE_WHERE]
    params: list = list(scope_birth_dates(today))

    if filters.facility_ids is not None:
        clause, ids = _facility_clause(filters.facility_ids)
        clauses.append(clause)
        params += ids

    if filters.micro_red:
        clauses.append("e.MicroRed = %s")
        params.append(filters.micro_red)
    if filters.facility_id is not None:
        clauses.append("p.Id_Establecimiento = %s")
        params.append(filters.facility_id)
    if filters.min_birth:
        clauses.append("p.Fecha_Nacimiento_Paciente >= %s")
        params.append(filters.min_birth)
    if filters.max_birth:
        clauses.append("p.Fecha_Nacimiento_Paciente <= %s")
        params.append(filters.max_birth)
    if filters.documents is not None:
        documents = filters.documents or [""]
        clauses.append(f"p.Numero_Documento_Paciente IN ({placeholders(len(documents))})")
        params += documents

    q = (filters.q or "").strip()
    if q:
        if q.isdigit():
            # Por documento del nino o, si la BD trae padres, por el DNI del padre/madre.
            options = ["p.Numero_Documento_Paciente LIKE %s"]
            params.append(f"{q}%")
            if await has_guardian_tables():
                options.append(
                    "p.Id_Paciente IN (SELECT pa.Id_Paciente FROM dbo.PACIENTE_APODERADO pa "
                    "JOIN dbo.MAESTRO_APODERADO a ON a.Id_Apoderado = pa.Id_Apoderado WHERE a.Numero_Documento LIKE %s)"
                )
                params.append(f"{q}%")
            clauses.append("(" + " OR ".join(options) + ")")
        else:
            for word in q.split()[:4]:
                clauses.append(
                    "(p.Nombres_Paciente LIKE %s OR p.Apellido_Paterno_Paciente LIKE %s OR p.Apellido_Materno_Paciente LIKE %s)"
                )
                params += [f"%{word}%"] * 3

    return " AND ".join(clauses), params


async def list_children(filters: ChildFilters, today: date, offset: int, limit: int) -> tuple[list[dict], int]:
    """Una pagina de ninos (un registro por documento) ordenada por apellidos, y el total del filtro."""
    where, params = await _where(filters, today)
    rows = await sqlserver_fetch(
        f"""
        WITH c AS (
            SELECT p.Numero_Documento_Paciente, p.Id_Tipo_Documento_Paciente, p.Fecha_Nacimiento_Paciente, p.Id_Genero,
                   p.Nombres_Paciente, p.Apellido_Paterno_Paciente, p.Apellido_Materno_Paciente,
                   p.Id_Establecimiento, e.Nombre_Establecimiento, e.MicroRed, e.Red,
                   ROW_NUMBER() OVER (PARTITION BY p.Numero_Documento_Paciente ORDER BY p.Fecha_Modificacion DESC) AS rn
            FROM dbo.MAESTRO_PACIENTE p
            LEFT JOIN dbo.MAESTRO_HIS_ESTABLECIMIENTO e ON e.Id_Establecimiento = p.Id_Establecimiento
            WHERE {where}
        )
        SELECT *, COUNT(*) OVER () AS total
        FROM c
        WHERE rn = 1
        ORDER BY Apellido_Paterno_Paciente, Apellido_Materno_Paciente, Nombres_Paciente, Numero_Documento_Paciente
        OFFSET %s ROWS FETCH NEXT %s ROWS ONLY
        """,
        tuple(params + [offset, limit]),
    )
    total = rows[0]["total"] if rows else 0
    if not rows and offset:
        # Pagina fuera de rango: igual se informa el total.
        count = await sqlserver_fetch(
            f"""
            SELECT COUNT(DISTINCT p.Numero_Documento_Paciente) AS total
            FROM dbo.MAESTRO_PACIENTE p
            LEFT JOIN dbo.MAESTRO_HIS_ESTABLECIMIENTO e ON e.Id_Establecimiento = p.Id_Establecimiento
            WHERE {where}
            """,
            tuple(params),
        )
        total = count[0]["total"] if count else 0
    return rows, total


async def search_documents(filters: ChildFilters, today: date, limit: int = 5000) -> list[str]:
    """Documentos que cumplen la busqueda/filtros de HIS (para cruzarlos con la cobertura)."""
    where, params = await _where(filters, today)
    rows = await sqlserver_fetch(
        f"""
        SELECT DISTINCT TOP {int(limit)} p.Numero_Documento_Paciente
        FROM dbo.MAESTRO_PACIENTE p
        LEFT JOIN dbo.MAESTRO_HIS_ESTABLECIMIENTO e ON e.Id_Establecimiento = p.Id_Establecimiento
        WHERE {where}
        """,
        tuple(params),
    )
    return [row["Numero_Documento_Paciente"].strip() for row in rows]


async def get_children_by_documents(documents: list[str]) -> dict[str, dict]:
    """Datos de HIS (nombres, establecimiento...) de una lista de documentos, uno por documento."""
    result: dict[str, dict] = {}
    for start in range(0, len(documents), CHUNK):
        chunk = documents[start:start + CHUNK]
        rows = await sqlserver_fetch(
            f"""
            SELECT p.Numero_Documento_Paciente, p.Id_Tipo_Documento_Paciente, p.Fecha_Nacimiento_Paciente, p.Id_Genero,
                   p.Nombres_Paciente, p.Apellido_Paterno_Paciente, p.Apellido_Materno_Paciente,
                   p.Id_Establecimiento, e.Nombre_Establecimiento, e.MicroRed, e.Red
            FROM dbo.MAESTRO_PACIENTE p
            LEFT JOIN dbo.MAESTRO_HIS_ESTABLECIMIENTO e ON e.Id_Establecimiento = p.Id_Establecimiento
            WHERE p.Numero_Documento_Paciente IN ({placeholders(len(chunk))})
            ORDER BY p.Fecha_Modificacion DESC
            """,
            tuple(chunk),
        )
        for row in rows:
            result.setdefault(row["Numero_Documento_Paciente"].strip(), row)
    return result


async def get_scope_facilities(today: date, facility_ids: Optional[list[int]] = None) -> list[dict]:
    """Establecimientos que tienen ninos en el alcance (cuando aun no hay calculo de cobertura).
    facility_ids: alcance territorial del usuario (None = toda la red)."""
    where, params = SCOPE_WHERE, list(scope_birth_dates(today))
    if facility_ids is not None:
        clause, ids = _facility_clause(facility_ids)
        where, params = f"{where} AND {clause}", params + ids
    return await sqlserver_fetch(
        f"""
        SELECT p.Id_Establecimiento, MAX(e.Nombre_Establecimiento) AS Nombre_Establecimiento, MAX(e.MicroRed) AS MicroRed,
               COUNT(DISTINCT p.Numero_Documento_Paciente) AS children
        FROM dbo.MAESTRO_PACIENTE p
        LEFT JOIN dbo.MAESTRO_HIS_ESTABLECIMIENTO e ON e.Id_Establecimiento = p.Id_Establecimiento
        WHERE {where}
        GROUP BY p.Id_Establecimiento
        """,
        tuple(params),
    )


# ---------- Conteos en vivo ----------

async def get_attentions_by_month(today: date) -> list[dict]:
    """Atenciones de ninos (menores de 12 anos) por ano y mes, desde enero de hace dos anos."""
    return await sqlserver_fetch(
        """
        SELECT YEAR(n.Fecha_Atencion) AS anio, MONTH(n.Fecha_Atencion) AS mes, COUNT(*) AS total
        FROM dbo.NOMINAL_TRAMA_NUEVO n
        WHERE n.Fecha_Atencion >= %s AND n.Fecha_Atencion <= %s
          AND (n.Tipo_Edad IN ('D', 'M') OR (n.Tipo_Edad = 'A' AND n.Edad_Reg < 12))
        GROUP BY YEAR(n.Fecha_Atencion), MONTH(n.Fecha_Atencion)
        """,
        (date(today.year - 2, 1, 1), today),
    )

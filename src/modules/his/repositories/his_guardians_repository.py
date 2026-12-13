import time

from ....core.cache import shared_cache
from ....core.config.config import config
from ....core.db.sqlserver import placeholders, sqlserver_fetch
from ..domain.his_domain import HisChildOfGuardian, HisGuardian

# El HIS-MINSA real no tiene padres; la BD de prueba (BDHIS_PRUEBA) si: MAESTRO_APODERADO y
# PACIENTE_APODERADO. Se comprueba si existen (y se recuerda unos minutos) para que todo lo demas
# funcione igual con cualquiera de las dos.
_TABLES_TTL_SECONDS = 300
_tables_cache: dict[str, tuple[bool, float]] = {}


async def _query_guardian_tables() -> bool:
    rows = await sqlserver_fetch(
        "SELECT CASE WHEN OBJECT_ID('dbo.MAESTRO_APODERADO', 'U') IS NOT NULL "
        "AND OBJECT_ID('dbo.PACIENTE_APODERADO', 'U') IS NOT NULL THEN 1 ELSE 0 END AS ok"
    )
    return bool(rows and rows[0]["ok"])


async def has_guardian_tables() -> bool:
    key = f"{config.mssql_host}:{config.mssql_port}/{config.mssql_db}"
    cached = _tables_cache.get(key)
    if cached and time.monotonic() - cached[1] < _TABLES_TTL_SECONDS:
        return cached[0]

    present = None
    if shared_cache.available():
        try:
            present = bool(await shared_cache.read_through(f"his:guardian-tables:{key}", _TABLES_TTL_SECONDS, _query_guardian_tables))
        except shared_cache.RedisUnavailable:
            pass
    if present is None:
        present = await _query_guardian_tables()
    _tables_cache[key] = (present, time.monotonic())
    return present


async def get_his_guardians_of_children(document_numbers: list[str]) -> dict[str, list[HisGuardian]]:
    if not document_numbers or not await has_guardian_tables():
        return {}

    rows = await sqlserver_fetch(
        f"""
        SELECT p.Numero_Documento_Paciente, a.Numero_Documento, a.Nombres, a.Apellido_Paterno, a.Apellido_Materno,
               a.Telefono, pa.Parentesco, pa.Es_Responsable
        FROM dbo.MAESTRO_PACIENTE p
        JOIN dbo.PACIENTE_APODERADO pa ON pa.Id_Paciente = p.Id_Paciente
        JOIN dbo.MAESTRO_APODERADO a ON a.Id_Apoderado = pa.Id_Apoderado
        WHERE p.Numero_Documento_Paciente IN ({placeholders(len(document_numbers))})
        ORDER BY pa.Es_Responsable DESC, pa.Parentesco
        """,
        tuple(document_numbers),
    )

    result: dict[str, list[HisGuardian]] = {}
    seen: set[tuple[str, str]] = set()
    for row in rows:
        child_document = row["Numero_Documento_Paciente"].strip()
        guardian = HisGuardian.from_row(row)
        if (child_document, guardian.document_number) in seen:
            continue
        seen.add((child_document, guardian.document_number))
        result.setdefault(child_document, []).append(guardian)
    return result


async def get_his_children_of_guardian(guardian_document: str) -> list[HisChildOfGuardian]:
    if not guardian_document or not await has_guardian_tables():
        return []

    rows = await sqlserver_fetch(
        """
        SELECT p.Numero_Documento_Paciente, p.Id_Tipo_Documento_Paciente, p.Fecha_Nacimiento_Paciente,
               p.Nombres_Paciente, p.Apellido_Paterno_Paciente, p.Apellido_Materno_Paciente, pa.Parentesco
        FROM dbo.MAESTRO_APODERADO a
        JOIN dbo.PACIENTE_APODERADO pa ON pa.Id_Apoderado = a.Id_Apoderado
        JOIN dbo.MAESTRO_PACIENTE p ON p.Id_Paciente = pa.Id_Paciente
        WHERE a.Numero_Documento = %s
          AND p.Id_Tipo_Documento_Paciente IN (1, 6)
          AND p.Fecha_Nacimiento_Paciente IS NOT NULL
        ORDER BY p.Fecha_Nacimiento_Paciente DESC
        """,
        (guardian_document.strip(),),
    )

    children: dict[str, HisChildOfGuardian] = {}
    for row in rows:
        child = HisChildOfGuardian.from_row(row)
        children.setdefault(child.document_number, child)
    return list(children.values())


# ---------- Lista de todos los padres de HIS ----------

def _document_list(documents: set[str]) -> str:
    """Lista SQL de DNIs ya validados (solo 8 digitos): se escribe en la consulta porque pueden ser miles
    y SQL Server admite ~2100 parametros."""
    safe = sorted(d for d in documents if d.isdigit() and len(d) == 8)
    return ", ".join(f"'{d}'" for d in safe) or "''"


async def list_his_guardians(
    q: str | None, registered: set[str] | None, include: bool, offset: int, limit: int,
    facility_ids: list[int] | None = None,
) -> tuple[list[dict], int]:
    """Una pagina de padres de HIS (ordenados por apellidos) y el total del filtro.
    `registered` + `include`: solo los que estan (o no estan) en ese conjunto de DNIs.
    `facility_ids`: alcance territorial (spec 007): solo padres con algun hijo en esos establecimientos."""
    if not await has_guardian_tables():
        return [], 0

    clauses, params = ["1 = 1"], []
    if facility_ids is not None:
        ids = [int(f) for f in facility_ids] or [-1]
        clauses.append(
            "a.Id_Apoderado IN (SELECT pa.Id_Apoderado FROM dbo.PACIENTE_APODERADO pa "
            f"JOIN dbo.MAESTRO_PACIENTE p ON p.Id_Paciente = pa.Id_Paciente WHERE p.Id_Establecimiento IN ({placeholders(len(ids))}))"
        )
        params += ids
    text = (q or "").strip()
    if text:
        if text.isdigit():
            # DNI del padre o DNI/CNV de uno de sus hijos
            clauses.append(
                "(a.Numero_Documento LIKE %s OR a.Id_Apoderado IN (SELECT pa.Id_Apoderado FROM dbo.PACIENTE_APODERADO pa "
                "JOIN dbo.MAESTRO_PACIENTE p ON p.Id_Paciente = pa.Id_Paciente WHERE p.Numero_Documento_Paciente LIKE %s))"
            )
            params += [f"{text}%", f"{text}%"]
        else:
            for word in text.split()[:4]:
                clauses.append("(a.Nombres LIKE %s OR a.Apellido_Paterno LIKE %s OR a.Apellido_Materno LIKE %s)")
                params += [f"%{word}%"] * 3
    if registered is not None:
        clauses.append(f"a.Numero_Documento {'IN' if include else 'NOT IN'} ({_document_list(registered)})")

    rows = await sqlserver_fetch(
        f"""
        SELECT a.Id_Apoderado, a.Numero_Documento, a.Nombres, a.Apellido_Paterno, a.Apellido_Materno,
               a.Telefono, a.Correo, COUNT(*) OVER () AS total
        FROM dbo.MAESTRO_APODERADO a
        WHERE {" AND ".join(clauses)}
        ORDER BY a.Apellido_Paterno, a.Apellido_Materno, a.Nombres, a.Numero_Documento
        OFFSET %s ROWS FETCH NEXT %s ROWS ONLY
        """,
        tuple(params + [offset, limit]),
    )
    total = rows[0]["total"] if rows else 0
    if not rows and offset:
        count = await sqlserver_fetch(
            f"SELECT COUNT(*) AS total FROM dbo.MAESTRO_APODERADO a WHERE {' AND '.join(clauses)}", tuple(params)
        )
        total = count[0]["total"] if count else 0
    return rows, total


async def get_children_of_guardian_ids(guardian_ids: list[str]) -> dict[str, list[dict]]:
    """Hijos (segun HIS) de una lista de Id_Apoderado."""
    if not guardian_ids:
        return {}
    rows = await sqlserver_fetch(
        f"""
        SELECT pa.Id_Apoderado, pa.Parentesco, p.Numero_Documento_Paciente, p.Id_Tipo_Documento_Paciente,
               p.Fecha_Nacimiento_Paciente, p.Nombres_Paciente, p.Apellido_Paterno_Paciente, p.Apellido_Materno_Paciente
        FROM dbo.PACIENTE_APODERADO pa
        JOIN dbo.MAESTRO_PACIENTE p ON p.Id_Paciente = pa.Id_Paciente
        WHERE pa.Id_Apoderado IN ({placeholders(len(guardian_ids))})
        ORDER BY p.Fecha_Nacimiento_Paciente DESC
        """,
        tuple(guardian_ids),
    )
    result: dict[str, list[dict]] = {}
    for row in rows:
        result.setdefault(row["Id_Apoderado"], []).append(row)
    return result

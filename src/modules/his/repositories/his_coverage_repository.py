"""Cobertura CRED de los ninos de HIS guardada en Postgres (tablas his_coverage_*, migracion 009)."""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from ....core.db.connection import get_connection, get_read_connection

LOCK_KEY = 820_419_009  # pg advisory lock: un solo calculo a la vez, aunque haya varios workers

CHILD_COLUMNS = [
    "document_number", "document_type", "birth_date", "gender", "birth_condition", "facility_id", "facility_name",
    "micro_red", "red", "attentions", "last_attention", "due", "done", "overdue", "coverage", "level",
]


# ---------- Corridas ----------

async def start_run(source: str) -> Optional[int]:
    """Registra una corrida; None si ya hay otra en curso (de este u otro proceso)."""
    conn = await get_connection()
    try:
        # Una corrida que quedo 'running' por un corte de mas de 3 horas se da por fallida.
        await conn.execute(
            "UPDATE his_coverage_runs SET status = 'error', error = 'Interrumpida', finished_at = NOW() "
            "WHERE status = 'running' AND started_at < NOW() - INTERVAL '3 hours'"
        )
        if await conn.fetchval("SELECT 1 FROM his_coverage_runs WHERE status = 'running' LIMIT 1"):
            return None
        return await conn.fetchval("INSERT INTO his_coverage_runs (source) VALUES ($1) RETURNING id", source)
    finally:
        await conn.close()


async def finish_run(run_id: int, status: str, children: int = 0, attentions: int = 0, error: Optional[str] = None) -> None:
    conn = await get_connection()
    try:
        await conn.execute(
            "UPDATE his_coverage_runs SET status = $2, children = $3, attentions = $4, error = $5, finished_at = NOW() WHERE id = $1",
            run_id, status, children, attentions, (error or "")[:2000] or None,
        )
    finally:
        await conn.close()


async def get_last_runs() -> dict:
    conn = await get_connection()
    try:
        last = await conn.fetchrow("SELECT * FROM his_coverage_runs ORDER BY id DESC LIMIT 1")
        last_ok = await conn.fetchrow("SELECT * FROM his_coverage_runs WHERE status = 'ok' ORDER BY id DESC LIMIT 1")
        return {"last": dict(last) if last else None, "last_ok": dict(last_ok) if last_ok else None}
    finally:
        await conn.close()


async def replace_snapshot(children: list[tuple], packages: list[tuple], services: list[tuple]) -> None:
    """Reemplaza el calculo anterior por el nuevo en una sola transaccion (quien lee ve uno u otro, nunca a medias)."""
    conn = await get_connection()
    try:
        async with conn.transaction():
            if not await conn.fetchval("SELECT pg_try_advisory_xact_lock($1)", LOCK_KEY):
                raise RuntimeError("Otro proceso esta guardando la cobertura")
            await conn.execute("TRUNCATE his_coverage_packages, his_coverage_children, his_coverage_services")
            await conn.copy_records_to_table("his_coverage_children", records=children, columns=CHILD_COLUMNS)
            await conn.copy_records_to_table(
                "his_coverage_packages", records=packages, columns=["document_number", "package_id", "due", "done", "overdue"]
            )
            await conn.copy_records_to_table(
                "his_coverage_services", records=services,
                columns=["facility_id", "service_id", "children", "due", "done", "overdue"],
            )
    finally:
        await conn.close()


# ---------- Lecturas ----------

def _child_filters(
    micro_red: Optional[str],
    facility_id: Optional[int],
    start: int = 1,
    alias: str = "c",
    facility_ids: Optional[list[int]] = None,
) -> tuple[str, list]:
    """facility_ids: alcance territorial (Id_Establecimiento de HIS); None = toda la red."""
    clauses, params = ["TRUE"], []
    if micro_red:
        params.append(micro_red)
        clauses.append(f"{alias}.micro_red = ${start + len(params) - 1}")
    if facility_id is not None:
        params.append(facility_id)
        clauses.append(f"{alias}.facility_id = ${start + len(params) - 1}")
    if facility_ids is not None:
        params.append(list(facility_ids))
        clauses.append(f"{alias}.facility_id = ANY(${start + len(params) - 1}::int[])")
    return " AND ".join(clauses), params


async def get_documents_by_facilities(facility_ids: list[int]) -> list[str]:
    """Documentos de los ninos de HIS de esos establecimientos (alcance territorial, spec 007)."""
    if not facility_ids:
        return []
    conn = await get_connection()
    try:
        rows = await conn.fetch(
            "SELECT document_number FROM his_coverage_children WHERE facility_id = ANY($1::int[])", list(facility_ids)
        )
        return [r["document_number"] for r in rows]
    finally:
        await conn.close()


# Nivel con los mismos cortes que el front (pct redondeado: 80% al dia, 50% con retraso).
LEVEL_SQL = """
    CASE WHEN {due} = 0 THEN 'pending'
         WHEN FLOOR({done} * 100.0 / {due} + 0.5) >= 80 THEN 'ok'
         WHEN FLOOR({done} * 100.0 / {due} + 0.5) >= 50 THEN 'late'
         ELSE 'critical' END
"""


async def get_stats(
    micro_red: Optional[str],
    facility_id: Optional[int],
    package_id: Optional[UUID],
    facility_ids: Optional[list[int]] = None,
) -> dict:
    conn = await get_read_connection()
    try:
        where, params = _child_filters(micro_red, facility_id, start=2 if package_id else 1, facility_ids=facility_ids)
        if package_id:
            base = f"""
                SELECT c.document_number, c.facility_id, c.facility_name, c.micro_red,
                       COALESCE(p.due, 0) AS due, COALESCE(p.done, 0) AS done, COALESCE(p.overdue, 0) AS overdue
                FROM his_coverage_children c
                LEFT JOIN his_coverage_packages p ON p.document_number = c.document_number AND p.package_id = $1
                WHERE {where}
            """
            args = [package_id, *params]
        else:
            base = f"""
                SELECT c.document_number, c.facility_id, c.facility_name, c.micro_red, c.due, c.done, c.overdue
                FROM his_coverage_children c WHERE {where}
            """
            args = params

        level = LEVEL_SQL.format(due="t.due", done="t.done")
        totals = f"""
            COUNT(*) FILTER (WHERE t.due > 0) AS children,
            COALESCE(SUM(t.due), 0) AS due, COALESCE(SUM(t.done), 0) AS done, COALESCE(SUM(t.overdue), 0) AS overdue,
            COUNT(*) FILTER (WHERE {level} = 'ok') AS ok,
            COUNT(*) FILTER (WHERE {level} = 'late') AS late,
            COUNT(*) FILTER (WHERE {level} = 'critical') AS critical,
            COUNT(*) FILTER (WHERE t.due = 0) AS pending
        """
        overall = await conn.fetchrow(f"WITH t AS ({base}) SELECT {totals} FROM t", *args)
        regions = await conn.fetch(
            f"WITH t AS ({base}) SELECT COALESCE(t.micro_red, '') AS id, {totals} FROM t GROUP BY t.micro_red", *args
        )
        facilities = await conn.fetch(
            f"""WITH t AS ({base})
                SELECT COALESCE(t.facility_id, 0) AS id, MAX(t.facility_name) AS name, MAX(t.micro_red) AS micro_red, {totals}
                FROM t GROUP BY t.facility_id""",
            *args,
        )

        # Por paquete: el nivel de cada nino se mide solo con las prestaciones de ese paquete.
        pkg_where, pkg_params = _child_filters(micro_red, facility_id, facility_ids=facility_ids)
        pkg_level = LEVEL_SQL.format(due="p.due", done="p.done")
        packages = await conn.fetch(
            f"""
            SELECT p.package_id::text AS id, COUNT(*) FILTER (WHERE p.due > 0) AS children,
                   SUM(p.due) AS due, SUM(p.done) AS done, SUM(p.overdue) AS overdue,
                   COUNT(*) FILTER (WHERE {pkg_level} = 'ok') AS ok
            FROM his_coverage_packages p
            JOIN his_coverage_children c ON c.document_number = p.document_number
            WHERE {pkg_where} {"AND p.package_id = $" + str(len(pkg_params) + 1) if package_id else ""}
            GROUP BY p.package_id
            """,
            *pkg_params, *([package_id] if package_id else []),
        )

        services = []
        if package_id:
            facility_scope = ""
            svc_params: list = [package_id]
            if facility_id is not None:
                svc_params.append(facility_id)
                facility_scope = "AND s.facility_id = $2"
            elif micro_red:
                svc_params.append(micro_red)
                facility_scope = "AND s.facility_id IN (SELECT DISTINCT COALESCE(facility_id, 0) FROM his_coverage_children WHERE micro_red = $2)"
            if facility_ids is not None:
                svc_params.append(list(facility_ids))
                facility_scope += f" AND s.facility_id = ANY(${len(svc_params)}::int[])"
            services = await conn.fetch(
                f"""
                SELECT s.service_id::text AS id, SUM(s.children) AS children, SUM(s.due) AS due, SUM(s.done) AS done, SUM(s.overdue) AS overdue
                FROM his_coverage_services s
                JOIN care_services cs ON cs.id = s.service_id
                WHERE cs.package_id = $1 {facility_scope}
                GROUP BY s.service_id
                """,
                *svc_params,
            )

        return {
            "overall": dict(overall),
            "regions": [dict(r) for r in regions],
            "facilities": [dict(r) for r in facilities],
            "packages": [dict(r) for r in packages],
            "services": [dict(r) for r in services],
        }
    finally:
        await conn.close()


async def get_summary(today: date, facility_ids: Optional[list[int]] = None) -> dict:
    conn = await get_read_connection()
    try:
        level = LEVEL_SQL.format(due="due", done="done")
        where, params = _child_filters(None, None, start=2, alias="his_coverage_children", facility_ids=facility_ids)
        row = await conn.fetchrow(
            f"""
            SELECT COUNT(*) AS children,
                   COUNT(*) FILTER (WHERE birth_date >= $1::date - 28) AS newborns,
                   COUNT(*) FILTER (WHERE birth_condition <> 'none') AS at_risk,
                   COALESCE(SUM(due), 0) AS due, COALESCE(SUM(done), 0) AS done, COALESCE(SUM(overdue), 0) AS overdue,
                   COUNT(*) FILTER (WHERE {level} = 'ok') AS ok,
                   COUNT(*) FILTER (WHERE {level} = 'critical') AS critical
            FROM his_coverage_children
            WHERE {where}
            """,
            today,
            *params,
        )
        return dict(row)
    finally:
        await conn.close()


async def get_facilities(facility_ids: Optional[list[int]] = None) -> list[dict]:
    conn = await get_read_connection()
    try:
        rows = await conn.fetch(
            """
            SELECT COALESCE(facility_id, 0) AS id, MAX(facility_name) AS name, MAX(micro_red) AS micro_red, COUNT(*) AS children
            FROM his_coverage_children
            WHERE ($1::int[] IS NULL OR facility_id = ANY($1::int[]))
            GROUP BY facility_id
            """,
            facility_ids,
        )
        return [dict(r) for r in rows]
    finally:
        await conn.close()


async def get_children_coverage(documents: list[str]) -> dict[str, dict]:
    if not documents:
        return {}
    conn = await get_read_connection()
    try:
        rows = await conn.fetch(
            "SELECT document_number, birth_condition, attentions, last_attention, due, done, overdue, coverage, level "
            "FROM his_coverage_children WHERE document_number = ANY($1::varchar[])",
            documents,
        )
        return {r["document_number"]: dict(r) for r in rows}
    finally:
        await conn.close()


async def list_by_coverage(
    level: Optional[str],
    condition: Optional[str],
    micro_red: Optional[str],
    facility_id: Optional[int],
    min_birth: Optional[date],
    max_birth: Optional[date],
    documents: Optional[list[str]],
    offset: int,
    limit: int,
    facility_ids: Optional[list[int]] = None,
) -> tuple[list[str], int]:
    """Documentos que cumplen el estado/condicion (ordenados: los mas atrasados primero) y el total."""
    conn = await get_read_connection()
    try:
        where, params = _child_filters(micro_red, facility_id, facility_ids=facility_ids)
        clauses = [where]

        def add(sql: str, value) -> None:
            params.append(value)
            clauses.append(sql.format(n=len(params)))

        if level:
            add("c.level = ${n}", level)
        if condition == "risk":
            clauses.append("c.birth_condition <> 'none'")
        elif condition:
            add("c.birth_condition = ${n}", condition)
        if min_birth:
            add("c.birth_date >= ${n}", min_birth)
        if max_birth:
            add("c.birth_date <= ${n}", max_birth)
        if documents is not None:
            add("c.document_number = ANY(${n}::varchar[])", documents)

        where_sql = " AND ".join(clauses)
        total = await conn.fetchval(f"SELECT COUNT(*) FROM his_coverage_children c WHERE {where_sql}", *params)
        rows = await conn.fetch(
            f"""
            SELECT c.document_number FROM his_coverage_children c WHERE {where_sql}
            ORDER BY CASE WHEN c.level = 'pending' THEN 1 ELSE 0 END, c.coverage, c.overdue DESC, c.document_number
            OFFSET ${len(params) + 1} LIMIT ${len(params) + 2}
            """,
            *params, offset, limit,
        )
        return [r["document_number"] for r in rows], total
    finally:
        await conn.close()


async def get_program_links(documents: list[str]) -> dict[str, list[dict]]:
    """Padres del programa (Postgres) vinculados a cada nino de HIS."""
    if not documents:
        return {}
    conn = await get_connection()
    try:
        rows = await conn.fetch(
            """
            SELECT l.document_number, g.id AS guardian_id, g.full_name, l.relationship, l.verified
            FROM guardian_his_children l JOIN guardians g ON g.id = l.guardian_id
            WHERE l.document_number = ANY($1::varchar[])
            ORDER BY g.full_name
            """,
            documents,
        )
        result: dict[str, list[dict]] = {}
        for r in rows:
            result.setdefault(r["document_number"], []).append(
                {"guardian_id": str(r["guardian_id"]), "full_name": r["full_name"], "relationship": r["relationship"], "verified": r["verified"]}
            )
        return result
    finally:
        await conn.close()


def serialize_run(run: Optional[dict]) -> Optional[dict]:
    if not run:
        return None
    return {
        key: (value.isoformat() if isinstance(value, (datetime, date)) else value)
        for key, value in run.items()
        if key in ("id", "source", "started_at", "finished_at", "status", "children", "attentions", "error")
    }


async def get_program_guardians() -> dict[str, dict]:
    """Padres registrados en SICNA (activos), por DNI: si tienen cuenta del portal y su id."""
    conn = await get_connection()
    try:
        rows = await conn.fetch("SELECT id, dni, user_id FROM guardians WHERE active")
        return {r["dni"]: {"id": str(r["id"]), "has_account": r["user_id"] is not None} for r in rows}
    finally:
        await conn.close()

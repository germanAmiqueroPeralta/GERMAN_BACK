from uuid import UUID

from ....core.db.connection import get_connection
from ..domain.child_domain import Child

# q se compara como el buscador que filtraba en el navegador: subcadena sin distinguir mayusculas.
# position() en vez de LIKE: "%" y "_" son texto normal.
FILTERS = """
    FROM children
    WHERE active = true
      AND ($1::uuid[] IS NULL OR health_facility_id = ANY($1::uuid[]))
      AND ($2::text IS NULL OR position(lower($2::text) IN lower(
              concat_ws(' ', first_names, last_names, dni, padron_code, mother_name))) > 0)
      AND ($3::uuid IS NULL OR health_facility_id = $3::uuid)
"""


async def get_children_page(
    facility_ids: list[UUID] | None, q: str | None, facility_id: UUID | None, limit: int, offset: int
) -> tuple[list[Child], int]:
    """facility_ids: alcance territorial (None = toda la red). Devuelve la pagina y el total filtrado."""
    conn = await get_connection()

    try:
        total = await conn.fetchval("SELECT count(*)" + FILTERS, facility_ids, q, facility_id)
        rows = await conn.fetch(
            """
            SELECT id, padron_code, medical_record_code, dni,
                   first_names, last_names, birth_date, gender, birth_condition,
                   mother_name, mother_dni, address, contact_phone, insurance,
                   health_facility_id, active, registered_by,
                   created_at, updated_at
            """
            + FILTERS
            + " ORDER BY last_names, first_names, id LIMIT $4 OFFSET $5",
            facility_ids,
            q,
            facility_id,
            limit,
            offset,
        )

        return [Child.from_row(row) for row in rows], total

    finally:
        await conn.close()

from uuid import UUID

from ....core.db.connection import get_connection


async def get_child_ids_by_facilities(facility_ids: list[UUID]) -> list[UUID]:
    """Ids de los ninos (activos o no) de esos establecimientos: alcance territorial de otros modulos."""
    if not facility_ids:
        return []

    conn = await get_connection()

    try:
        rows = await conn.fetch(
            "SELECT id FROM children WHERE health_facility_id = ANY($1::uuid[])",
            facility_ids,
        )
        return [row["id"] for row in rows]

    finally:
        await conn.close()

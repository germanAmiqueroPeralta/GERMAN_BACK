from uuid import UUID

from ....core.db.connection import get_connection
from ..domain.health_facility_domain import HealthFacility


async def get_health_facilities_by_regions(region_ids: list[UUID]) -> list[HealthFacility]:
    """Establecimientos (activos e inactivos) de esas micro redes: definen el alcance territorial."""
    if not region_ids:
        return []

    conn = await get_connection()

    try:
        rows = await conn.fetch(
            """
            SELECT id, name, region_id, active, created_at, his_id, renipress
            FROM health_facilities
            WHERE region_id = ANY($1::uuid[])
            ORDER BY name
            """,
            list(region_ids),
        )

        return [HealthFacility.from_row(row) for row in rows]

    finally:
        await conn.close()

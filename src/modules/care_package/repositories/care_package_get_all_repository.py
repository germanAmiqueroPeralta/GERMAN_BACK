from ....core.db.connection import get_connection
from ..domain.care_package_domain import CarePackage


async def get_all_care_packages(include_inactive: bool = False) -> list[CarePackage]:
    conn = await get_connection()

    try:
        rows = await conn.fetch(
            """
            SELECT id, code, name, description, min_age_days, max_age_days,
                   at_risk_newborn_only, sort_order, active, created_at, updated_at
            FROM care_packages
            WHERE active = true OR $1::boolean
            ORDER BY sort_order, min_age_days
            """,
            include_inactive,
        )

        return [CarePackage.from_row(row) for row in rows]

    finally:
        await conn.close()

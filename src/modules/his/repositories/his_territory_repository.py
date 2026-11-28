"""Acceso a datos de la sincronizacion de Territorio: lee el catalogo de HIS-MINSA (SQL Server) y escribe
micro redes y establecimientos en PostgreSQL dentro de una sola transaccion."""

from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional
from uuid import UUID

from ....core.db.connection import get_connection
from ....core.db.sqlserver import placeholders, sqlserver_fetch


async def fetch_his_catalog(networks: list[str]) -> list[dict]:
    """Establecimientos de HIS de las redes indicadas (uno por Id_Establecimiento)."""
    rows = await sqlserver_fetch(
        f"""
        SELECT Id_Establecimiento, Nombre_Establecimiento, Codigo_Disa, Codigo_Red, Red, Codigo_MicroRed, MicroRed, Codigo_Unico
        FROM dbo.MAESTRO_HIS_ESTABLECIMIENTO
        WHERE Red IN ({placeholders(len(networks))})
        """,
        tuple(networks),
    )
    seen: dict[int, dict] = {}
    for row in rows:
        seen.setdefault(row["Id_Establecimiento"], row)
    return list(seen.values())


class TerritoryTransaction:
    """Operaciones de escritura del territorio; todas corren en la misma transaccion."""

    def __init__(self, conn):
        self._conn = conn

    async def regions(self) -> list[dict]:
        return [dict(r) for r in await self._conn.fetch("SELECT id, name, health_network, active, his_code FROM regions")]

    async def facilities(self) -> list[dict]:
        return [
            dict(f)
            for f in await self._conn.fetch("SELECT id, name, region_id, active, his_id, renipress FROM health_facilities")
        ]

    async def link_region(self, region_id: UUID, his_code: str, network: str) -> None:
        await self._conn.execute(
            "UPDATE regions SET his_code = $2, health_network = $3, active = TRUE WHERE id = $1", region_id, his_code, network
        )

    async def create_region(self, region_id: UUID, name: str, network: str, his_code: str) -> None:
        await self._conn.execute(
            "INSERT INTO regions (id, name, health_network, active, his_code) VALUES ($1, $2, $3, TRUE, $4)",
            region_id, name, network, his_code,
        )

    async def update_region(self, region_id: UUID, name: str, network: str) -> None:
        await self._conn.execute(
            "UPDATE regions SET name = $2, health_network = $3, active = TRUE WHERE id = $1", region_id, name, network
        )

    async def deactivate_region(self, region_id: UUID) -> None:
        await self._conn.execute("UPDATE regions SET active = FALSE WHERE id = $1", region_id)

    async def link_facility(self, facility_id: UUID, his_id: int, renipress: Optional[str], region_id: UUID) -> None:
        await self._conn.execute(
            "UPDATE health_facilities SET his_id = $2, renipress = $3, region_id = $4, active = TRUE WHERE id = $1",
            facility_id, his_id, renipress, region_id,
        )

    async def create_facility(
        self, facility_id: UUID, name: str, region_id: UUID, his_id: int, renipress: Optional[str]
    ) -> None:
        await self._conn.execute(
            "INSERT INTO health_facilities (id, name, region_id, active, his_id, renipress) VALUES ($1, $2, $3, TRUE, $4, $5)",
            facility_id, name, region_id, his_id, renipress,
        )

    async def update_facility(self, facility_id: UUID, name: str, region_id: UUID, renipress: Optional[str]) -> None:
        await self._conn.execute(
            "UPDATE health_facilities SET name = $2, region_id = $3, active = TRUE, renipress = $4 WHERE id = $1",
            facility_id, name, region_id, renipress,
        )

    async def deactivate_facility(self, facility_id: UUID) -> None:
        await self._conn.execute("UPDATE health_facilities SET active = FALSE WHERE id = $1", facility_id)


@asynccontextmanager
async def territory_transaction() -> AsyncIterator[TerritoryTransaction]:
    conn = await get_connection()
    try:
        async with conn.transaction():
            yield TerritoryTransaction(conn)
    finally:
        await conn.close()

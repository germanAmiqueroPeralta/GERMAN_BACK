"""Sincroniza Territorio (micro redes y establecimientos de SICNA) con el catalogo de HIS-MINSA.

Toma de MAESTRO_HIS_ESTABLECIMIENTO las redes configuradas (HIS_NETWORKS, p. ej. HUAMANGA) y:
- crea las micro redes y establecimientos nuevos;
- actualiza el nombre o la micro red de los que cambiaron en HIS;
- desactiva (no borra) los que ya no estan en HIS.
Cada fila queda unida a su codigo de HIS (regions.his_code / health_facilities.his_id). Las micro redes y
establecimientos que ya existian en SICNA se unen por nombre la primera vez, conservando su nombre.
"""

import asyncio
import re
import unicodedata
from typing import Optional
from uuid import uuid4

from ....core.config.config import config
from ....core.db.connection import get_connection
from ....core.db.sqlserver import placeholders, sqlserver_fetch
from ....core.logger.logger import logger
from ..domain.his_domain import clean

NO_MICRORED = "NO PERTENECE A NINGUNA MICRORED"
FACILITY_PREFIXES = (
    "CENTRO DE SALUD", "PUESTO DE SALUD", "HOSPITAL REGIONAL", "HOSPITAL", "CLINICA", "POLICLINICO",
    "C.S.", "P.S.", "CS", "PS",
)
SMALL_WORDS = {"de", "del", "la", "las", "los", "el", "y", "e", "en"}

_lock = asyncio.Lock()


def normalize(text: Optional[str]) -> str:
    """Para comparar nombres: sin tildes, mayusculas, sin signos ni espacios dobles."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^A-Za-z0-9 ]", " ", text).upper().split())


def core_name(text: Optional[str]) -> str:
    """Nombre del establecimiento sin "CENTRO DE SALUD", "PUESTO DE SALUD"..., sin articulo inicial y sin el
    "(...)" final (el que se agrega para distinguir nombres repetidos)."""
    name = normalize(re.sub(r"\s*\([^)]*\)\s*$", "", text or ""))
    for prefix in FACILITY_PREFIXES:
        p = normalize(prefix)
        if name.startswith(p + " "):
            name = name[len(p) + 1:]
            break
    for article in ("LOS ", "LAS ", "EL ", "LA "):
        if name.startswith(article):
            name = name[len(article):]
    return name


def pretty(text: Optional[str]) -> str:
    """'CENTRO DE SALUD SAN JUAN BAUTISTA' -> 'Centro de Salud San Juan Bautista'."""
    words = " ".join((text or "").split()).lower().split(" ")
    return " ".join(w if (i and w in SMALL_WORDS) else w[:1].upper() + w[1:] for i, w in enumerate(words) if w)


def region_label(micro_red: str) -> str:
    return "Sin micro red" if normalize(micro_red) == normalize(NO_MICRORED) else pretty(micro_red)


async def fetch_his_catalog(networks: list[str]) -> list[dict]:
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


def _unique_name(base: str, taken: set[str], extra: str) -> str:
    """Los nombres son unicos en SICNA; si ya existe (p. ej. dos "Santa Rosa"), se agrega la micro red."""
    name = base
    if normalize(name) in taken:
        name = f"{base} ({extra})"
    n = 2
    while normalize(name) in taken:
        name = f"{base} ({extra} {n})"
        n += 1
    taken.add(normalize(name))
    return name


async def sync_territory() -> dict:
    """Sincroniza ahora. Devuelve cuantas micro redes y establecimientos creo, actualizo y desactivo."""
    if not config.mssql_user:
        raise RuntimeError("HIS-MINSA (SQL Server) no esta configurado")
    if _lock.locked():
        raise RuntimeError("Ya se esta sincronizando el territorio")

    async with _lock:
        catalog = await fetch_his_catalog(config.his_networks)
        if not catalog:
            raise RuntimeError(f"HIS-MINSA no tiene establecimientos de la red {', '.join(config.his_networks)}")

        stats = {"regions_created": 0, "regions_updated": 0, "regions_deactivated": 0,
                 "facilities_created": 0, "facilities_updated": 0, "facilities_deactivated": 0}

        conn = await get_connection()
        try:
            async with conn.transaction():
                regions = [dict(r) for r in await conn.fetch("SELECT id, name, health_network, active, his_code FROM regions")]
                facilities = [dict(f) for f in await conn.fetch("SELECT id, name, region_id, active, his_id, renipress FROM health_facilities")]
                region_names = {normalize(r["name"]) for r in regions}
                facility_names = {normalize(f["name"]) for f in facilities}

                # ---- Micro redes ----
                his_regions: dict[str, dict] = {}
                for row in catalog:
                    code = f"{row['Codigo_Disa']}-{clean(row['Codigo_Red'])}-{clean(row['Codigo_MicroRed'])}"
                    his_regions.setdefault(code, {"code": code, "micro_red": clean(row["MicroRed"]) or NO_MICRORED,
                                                  "network": pretty(clean(row["Red"]))})

                region_by_code: dict[str, dict] = {}
                for code, info in his_regions.items():
                    label = region_label(info["micro_red"])
                    current = next((r for r in regions if r["his_code"] == code), None)
                    if current is None:
                        # Primera vez: se une por nombre a una micro red que ya existia en SICNA.
                        current = next((r for r in regions if not r["his_code"] and normalize(r["name"]) == normalize(label)), None)
                        if current is not None:
                            await conn.execute(
                                "UPDATE regions SET his_code = $2, health_network = $3, active = TRUE WHERE id = $1",
                                current["id"], code, info["network"],
                            )
                            current.update(his_code=code, active=True)
                            stats["regions_updated"] += 1
                    if current is None:
                        name = _unique_name(label, region_names, info["network"])
                        new_id = uuid4()
                        await conn.execute(
                            "INSERT INTO regions (id, name, health_network, active, his_code) VALUES ($1, $2, $3, TRUE, $4)",
                            new_id, name, info["network"], code,
                        )
                        current = {"id": new_id, "name": name, "health_network": info["network"], "active": True, "his_code": code}
                        regions.append(current)
                        stats["regions_created"] += 1
                    else:
                        changed = normalize(current["name"]) != normalize(label) or not current["active"]
                        if changed:
                            name = current["name"] if normalize(current["name"]) == normalize(label) else _unique_name(label, region_names, info["network"])
                            await conn.execute(
                                "UPDATE regions SET name = $2, health_network = $3, active = TRUE WHERE id = $1",
                                current["id"], name, info["network"],
                            )
                            current.update(name=name, active=True)
                            stats["regions_updated"] += 1
                    region_by_code[code] = current

                # ---- Establecimientos ----
                his_ids = set()
                for row in catalog:
                    his_id = row["Id_Establecimiento"]
                    his_ids.add(his_id)
                    code = f"{row['Codigo_Disa']}-{clean(row['Codigo_Red'])}-{clean(row['Codigo_MicroRed'])}"
                    region = region_by_code[code]
                    his_name = clean(row["Nombre_Establecimiento"]) or f"Establecimiento {his_id}"
                    renipress = clean(row["Codigo_Unico"])

                    current = next((f for f in facilities if f["his_id"] == his_id), None)
                    if current is None:
                        current = next(
                            (f for f in facilities if f["his_id"] is None and core_name(f["name"]) == core_name(his_name)), None
                        )
                        if current is not None:
                            await conn.execute(
                                "UPDATE health_facilities SET his_id = $2, renipress = $3, region_id = $4, active = TRUE WHERE id = $1",
                                current["id"], his_id, renipress, region["id"],
                            )
                            current.update(his_id=his_id, region_id=region["id"], active=True, renipress=renipress)
                            stats["facilities_updated"] += 1
                            continue
                        name = _unique_name(pretty(his_name), facility_names, region["name"])
                        new_id = uuid4()
                        await conn.execute(
                            "INSERT INTO health_facilities (id, name, region_id, active, his_id, renipress) VALUES ($1, $2, $3, TRUE, $4, $5)",
                            new_id, name, region["id"], his_id, renipress,
                        )
                        facilities.append({"id": new_id, "name": name, "region_id": region["id"], "active": True, "his_id": his_id, "renipress": renipress})
                        stats["facilities_created"] += 1
                        continue

                    renamed = core_name(current["name"]) != core_name(his_name)
                    if renamed or current["region_id"] != region["id"] or not current["active"] or current["renipress"] != renipress:
                        name = _unique_name(pretty(his_name), facility_names, region["name"]) if renamed else current["name"]
                        await conn.execute(
                            "UPDATE health_facilities SET name = $2, region_id = $3, active = TRUE, renipress = $4 WHERE id = $1",
                            current["id"], name, region["id"], renipress,
                        )
                        current.update(name=name, region_id=region["id"], active=True, renipress=renipress)
                        stats["facilities_updated"] += 1

                # ---- Lo que salio de HIS: se desactiva (no se borra: hay ninos, usuarios y reclamos que lo usan) ----
                for f in facilities:
                    if f["his_id"] is not None and f["his_id"] not in his_ids and f["active"]:
                        await conn.execute("UPDATE health_facilities SET active = FALSE WHERE id = $1", f["id"])
                        stats["facilities_deactivated"] += 1
                for r in regions:
                    if r["his_code"] is not None and r["his_code"] not in region_by_code and r["active"]:
                        await conn.execute("UPDATE regions SET active = FALSE WHERE id = $1", r["id"])
                        stats["regions_deactivated"] += 1
        finally:
            await conn.close()

        stats["networks"] = config.his_networks
        stats["his_facilities"] = len(catalog)
        stats["his_regions"] = len(his_regions)
        logger.info(f"Territorio sincronizado con HIS-MINSA: {stats}")
        return stats

"""Vincula solos los hijos que HIS asocia al DNI de un padre (tablas MAESTRO_APODERADO / PACIENTE_APODERADO).

Cuando:
- El padre se registra o vincula un hijo y HIS lo confirma (ya probo conocer el documento y la fecha
  de nacimiento de un hijo): se le vinculan todos los demas.
- El admin o el coordinador registra al padre (lo identifico en persona).
- Cada vez que se abre su portal o su ficha, si ya tiene algun vinculo verificado: asi le aparecen
  los hijos que HIS registre despues.

Nunca vuelve a agregar un hijo que el personal desvinculo o rechazo a proposito (guardian_his_exclusions).
Con el HIS-MINSA real, que no trae padres, no hace nada.
"""

from typing import Optional
from uuid import UUID

from ....core.logger.logger import logger
from ...guardian.domain.guardian_domain import Guardian
from ...his.services.his_service import hisService
from ..domain.guardian_his_child_domain import GuardianHisChild
from ..repositories.guardian_his_child_repositories import guardianHisChildRepository
from ..repositories.guardian_his_exclusion_repository import get_excluded_documents


async def sync_from_his(
    guardian: Optional[Guardian],
    linked_by: Optional[UUID] = None,
    trusted: bool = False,
    requested_by: Optional[UUID] = None,
) -> int:
    """Vincula (o aprueba) los hijos de HIS del padre. `trusted`: el personal lo identifico, no hace falta
    que ya tenga un vinculo verificado. Devuelve cuantos vinculos agrego o aprobo.

    `linked_by`: usuario del personal que provoco la sincronizacion (queda en `linked_by` de los vinculos
    nuevos y en `verified_by` de los pendientes que se aprueban).
    `requested_by`: usuario del propio padre cuando la sincronizacion la provoca el portal (registro,
    vincular un hijo o abrir el portal). Solo se usa como `linked_by` de los vinculos nuevos, para que no
    queden en NULL; `verified_by` sigue en NULL porque la aprobacion la hizo HIS, no el personal."""
    if guardian is None or not guardian.dni or not getattr(guardian, "active", True):
        return 0

    his_children = await hisService.children_of(guardian.dni)
    if not his_children:
        return 0

    links = {link.document_number: link for link in await guardianHisChildRepository.get_all(guardian.id, None)}
    if not trusted and not any(link.verified for link in links.values()):
        return 0  # aun no demostro ser el padre: no se le muestra ningun nino

    excluded = await get_excluded_documents(guardian.id)
    changed = 0
    for child in his_children:
        if child.document_number in excluded or child.birth_date is None:
            continue
        link = links.get(child.document_number)
        if link is None:
            created = await guardianHisChildRepository.create(
                GuardianHisChild(
                    guardian_id=guardian.id,
                    document_number=child.document_number,
                    birth_date=child.birth_date,
                    relationship=child.relationship,
                    linked_by=linked_by or requested_by,
                    verified=True,
                )
            )
            changed += created is not None
        elif not link.verified:
            # Import local: los servicios de guardian importan este archivo (evita un import circular).
            from ...guardian.services.guardians_service import guardianService

            changed += await guardianService.approve_pending_link("his", guardian.id, child.document_number, linked_by)

    if changed:
        logger.info(f"Vinculos automaticos desde HIS: {changed} para el padre {guardian.id}")
    return changed


async def safe_sync_from_his(
    guardian: Optional[Guardian],
    linked_by: Optional[UUID] = None,
    trusted: bool = False,
    requested_by: Optional[UUID] = None,
) -> int:
    """Igual que sync_from_his, pero si HIS no responde no interrumpe lo que se estaba haciendo."""
    try:
        return await sync_from_his(guardian, linked_by, trusted, requested_by)
    except Exception as err:
        logger.error(f"No se pudieron vincular automaticamente los hijos de HIS: {err}")
        return 0

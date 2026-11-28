from datetime import date
from uuid import UUID

from ...child.domain.child_domain import Child
from ...child.services.children_service import childService
from ...child_guardian.domain.child_guardian_domain import ChildGuardian
from ...guardian_his_child.domain.guardian_his_child_domain import GuardianHisChild
from ...his.domain.his_domain import HisChild
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from ...his.services.his_service import hisService
from ..domain.guardian_domain import Guardian
from ..domain.guardian_errors import GuardianChildNotFoundError, GuardianConflictError
from .guardian_link_guard_service import ensure_link_allowed, record_link_attempt


async def find_child(identifier: str, birth_date: date) -> Child | HisChild:
    identifier = identifier.strip()
    child = await childService.find_by_identifier(identifier, birth_date)

    if child is not None:
        return child

    his_child = await hisService.find_child(identifier, birth_date) if identifier.isdigit() and len(identifier) == 8 else None

    if his_child is None:
        raise GuardianChildNotFoundError(
            "No encontramos a ningun nino con ese DNI o codigo de padron y esa fecha de nacimiento"
        )

    return his_child


def summary(child: Child | HisChild, relationship: str) -> dict:
    if isinstance(child, HisChild):
        return {
            "source": "his",
            "id": child.portal_id,
            "padron_code": child.document_number,
            "full_name": f"{child.document_type} {child.document_number}",
            "birth_date": child.birth_date.isoformat(),
            "relationship": relationship,
        }

    return {
        "source": "sicna",
        "id": str(child.id),
        "padron_code": child.padron_code,
        "full_name": f"{child.first_names} {child.last_names}",
        "birth_date": child.birth_date.isoformat(),
        "relationship": relationship,
    }


def pending_summary(identifier: str, relationship: str) -> dict:
    tail = identifier.strip()[-4:]
    return {
        "status": "pending",
        "identifier": f"****{tail}",
        "relationship": relationship,
        "message": "Tu solicitud quedo pendiente: el establecimiento de salud verificara que eres el padre o apoderado",
    }


def verified_summary(identifier: str, relationship: str) -> dict:
    tail = identifier.strip()[-4:]
    return {
        "status": "verified",
        "identifier": f"****{tail}",
        "relationship": relationship,
        "message": "HIS-MINSA confirma que eres su padre, madre o apoderado: ya puedes ver su seguimiento",
    }


async def his_confirmed_relationship(guardian_dni: str | None, child: Child | HisChild) -> str | None:
    """Si HIS registra a este DNI como madre, padre o apoderado del nino, devuelve ese parentesco.

    Ademas del DNI del adulto, quien se registra ya probo conocer el documento y la fecha de
    nacimiento del nino; con las dos cosas el vinculo se aprueba sin esperar al establecimiento.
    """
    if not guardian_dni or not isinstance(child, HisChild):
        return None
    his_guardian = await hisService.confirm_guardian(guardian_dni, child.document_number)
    return his_guardian.relationship if his_guardian else None


async def attach_child(guardian: Guardian, child: Child | HisChild, relationship: str, verified: bool = True) -> dict:
    # Import local: child_guardian y guardian_his_child importan guardians_service (evita un import circular).
    from ...child_guardian.services.child_guardians_service import childGuardianService
    from ...guardian_his_child.services.guardian_his_children_service import guardianHisChildService

    if isinstance(child, HisChild):
        created = await guardianHisChildService.save(
            GuardianHisChild(
                guardian_id=guardian.id,
                document_number=child.document_number,
                birth_date=child.birth_date,
                relationship=relationship,
                linked_by=guardian.user_id,
                verified=verified,
            )
        )
        if created is None:
            raise GuardianConflictError("Ese nino ya esta vinculado a tu cuenta")
        return summary(child, relationship)

    if await childGuardianService.get_by_id(child.id, guardian.id) is not None:
        raise GuardianConflictError("Ese nino ya esta vinculado a tu cuenta")

    await childGuardianService.save(
        ChildGuardian(child_id=child.id, guardian_id=guardian.id, relationship=relationship, verified=verified)
    )
    return summary(child, relationship)


async def find_child_self_service(identifier: str, birth_date: date, ip: str | None, user_id: UUID | None) -> Child | HisChild:
    await ensure_link_allowed(identifier, ip, user_id)

    try:
        child = await find_child(identifier, birth_date)
    except GuardianChildNotFoundError:
        await record_link_attempt(identifier, ip, user_id, False)
        raise

    await record_link_attempt(identifier, ip, user_id, True)
    return child


async def link_child_self_service(
    guardian: Guardian, identifier: str, birth_date: date, relationship: str, ip: str | None
) -> dict:
    child = await find_child_self_service(identifier, birth_date, ip, guardian.user_id)
    his_relationship = await his_confirmed_relationship(guardian.dni, child)

    try:
        await attach_child(guardian, child, his_relationship or relationship, verified=his_relationship is not None)
    except GuardianConflictError:
        pass

    if his_relationship:
        # HIS lo confirmo con este hijo: se le vinculan tambien todos sus otros hijos de HIS.
        await safe_sync_from_his(guardian)
        return verified_summary(identifier, his_relationship)
    return pending_summary(identifier, relationship)

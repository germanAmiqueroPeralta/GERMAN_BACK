from datetime import date
from uuid import uuid4

from ...child.domain.child_domain import Child
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from ...his.domain.his_domain import HisChild
from ...user.services.users_service import userService
from ..domain.guardian_domain import Guardian
from ..domain.guardian_errors import GuardianChildNotFoundError, GuardianConflictError
from ..repositories.guardian_repositories import guardianRepository
from .guardian_account_service import create_account, validate_new_account
from .guardian_link_child_service import (
    attach_child,
    find_child_self_service,
    his_confirmed_relationship,
    pending_summary,
    verified_summary,
)
from .guardian_link_guard_service import record_link_attempt

# Mismo mensaje que find_child cuando el nino no existe: quien intenta adivinar no distingue
# "el nino no existe" de "el nino existe pero no es hijo de ese padre" (sin enumeracion).
CHILD_NOT_FOUND_MESSAGE = "No encontramos a ningun nino con ese DNI o codigo de padron y esa fecha de nacimiento"
ALREADY_VERIFIED_MESSAGE = "Ese nino ya esta vinculado y verificado en tu cuenta: ya puedes ver su seguimiento"


async def existing_link(guardian: Guardian, child: Child | HisChild):
    """Vinculo ya guardado entre el padre y el nino (child_guardian o guardian_his_children), o None."""
    # Import local: child_guardian y guardian_his_child importan guardians_service (evita un import circular).
    from ...child_guardian.services.child_guardians_service import childGuardianService
    from ...guardian_his_child.services.guardian_his_children_service import guardianHisChildService

    if isinstance(child, HisChild):
        links = await guardianHisChildService.get_all(guardian.id, child.document_number)
        return links[0] if links else None
    return await childGuardianService.get_by_id(child.id, guardian.id)


async def link_with_status(
    guardian: Guardian, child: Child | HisChild, relationship: str, his_relationship: str | None
) -> tuple[bool, str, bool]:
    """Crea el vinculo o reutiliza el existente y devuelve el estado REAL guardado.

    Reglas (P003):
    - No habia vinculo: se crea verificado si HIS confirma el parentesco, si no queda pendiente.
    - Ya habia vinculo verificado: se deja como esta y se informa "verified".
    - Ya habia vinculo pendiente y HIS confirma el parentesco: se aprueba (verified_by = NULL: lo aprobo
      HIS, no el personal), igual que hace la sincronizacion automatica con HIS.
    - Ya habia vinculo pendiente y HIS no confirma: sigue pendiente y se informa "pending".

    Devuelve (verificado, parentesco guardado, ya_existia).
    """
    current = await existing_link(guardian, child)

    if current is None:
        stored_relationship = his_relationship or relationship
        try:
            await attach_child(guardian, child, stored_relationship, verified=his_relationship is not None)
            return his_relationship is not None, stored_relationship, False
        except GuardianConflictError:
            current = await existing_link(guardian, child)  # otra peticion lo creo a la vez
            if current is None:
                raise

    stored_relationship = current.relationship or relationship
    if current.verified:
        return True, stored_relationship, True

    if his_relationship:
        source, key = ("his", child.document_number) if isinstance(child, HisChild) else ("sicna", str(child.id))
        if not await guardianRepository.approve_pending_link(source, guardian.id, key, None):
            current = await existing_link(guardian, child)
            return bool(current and current.verified), stored_relationship, True
        return True, stored_relationship, True

    return False, stored_relationship, True


def link_summary(identifier: str, relationship: str, verified: bool, already_linked: bool, his_confirmed: bool) -> dict:
    if not verified:
        return pending_summary(identifier, relationship)
    data = verified_summary(identifier, relationship)
    if already_linked and not his_confirmed:
        data["message"] = ALREADY_VERIFIED_MESSAGE
    return data


async def ensure_related_to_existing_guardian(
    guardian: Guardian, child: Child | HisChild, his_relationship: str | None, identifier: str, ip: str | None
) -> None:
    """Un padre registrado por el personal (sin cuenta) solo se puede reclamar con un hijo SUYO.

    Vale un vinculo verificado ya guardado (SICNA o HIS) o que HIS-MINSA confirme el parentesco del DNI
    con ese nino. Si no, se responde lo mismo que si el nino no existiera y se cuenta como intento
    fallido (portal_link_attempts, por HMAC del identificador y por IP).
    """
    if his_relationship is not None:
        return

    link = await existing_link(guardian, child)
    if link is not None and link.verified:
        return

    await record_link_attempt(identifier, ip, None, False)
    raise GuardianChildNotFoundError(CHILD_NOT_FOUND_MESSAGE)


async def register(
    dni: str,
    full_name: str,
    phone: str | None,
    email: str | None,
    password: str,
    child_identifier: str,
    child_birth_date: date,
    relationship: str,
    ip: str | None = None,
) -> dict:
    guardian = await guardianRepository.get_by_dni(dni)

    if guardian is not None and guardian.user_id is not None:
        raise GuardianConflictError("Ya existe una cuenta para este DNI, inicia sesion con tu DNI y contrasena")

    if guardian is not None and not guardian.active:
        raise GuardianConflictError("Tu registro de padre esta inactivo, acercate a tu establecimiento de salud")

    if await userService.get_by_username(dni) is not None:
        raise GuardianConflictError("Ya existe un usuario con este DNI, inicia sesion")

    await validate_new_account(guardian, dni, dni, password)
    child = await find_child_self_service(child_identifier, child_birth_date, ip, None)
    his_relationship = await his_confirmed_relationship(dni, child)

    is_new = guardian is None
    if not is_new:
        # P002: reutilizar el registro del padre exige que el nino indicado sea suyo.
        await ensure_related_to_existing_guardian(guardian, child, his_relationship, child_identifier, ip)

    if is_new:
        guardian = await guardianRepository.create(
            Guardian(id=uuid4(), full_name=full_name, dni=dni, phone=phone, email=email)
        )

    try:
        verified, stored_relationship, already_linked = await link_with_status(
            guardian, child, relationship, his_relationship
        )
        guardian = await create_account(guardian, dni, password)
    except Exception:
        if is_new:
            await guardianRepository.discard_new(guardian.id)
        raise

    if verified:
        # Ya demostro ser el padre: se le vinculan tambien sus otros hijos de HIS (linked_by = su usuario).
        await safe_sync_from_his(guardian, requested_by=guardian.user_id)

    summary = link_summary(child_identifier, stored_relationship, verified, already_linked, his_relationship is not None)
    return {"guardian": guardian.to_dict(), "username": dni, "child": summary}

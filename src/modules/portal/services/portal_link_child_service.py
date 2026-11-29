from datetime import date
from uuid import UUID

from ...guardian.services.guardian_link_child_service import find_child_self_service, his_confirmed_relationship
from ...guardian.services.guardian_register_service import link_summary, link_with_status
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from .portal_access_service import get_guardian


async def link_child(user_id: UUID, identifier: str, birth_date: date, relationship: str, ip: str | None = None) -> dict:
    """Vincular otro hijo desde el portal. El estado de la respuesta es siempre el estado guardado:
    vinculo nuevo o pendiente + HIS confirma -> verificado; ya verificado -> "verified"; resto -> "pending"."""
    guardian = await get_guardian(user_id)
    child = await find_child_self_service(identifier, birth_date, ip, guardian.user_id)
    his_relationship = await his_confirmed_relationship(guardian.dni, child)

    verified, stored_relationship, already_linked = await link_with_status(guardian, child, relationship, his_relationship)

    if verified:
        # Ya demostro ser el padre: se le vinculan tambien sus otros hijos de HIS (linked_by = su usuario).
        await safe_sync_from_his(guardian, requested_by=guardian.user_id)

    return link_summary(identifier, stored_relationship, verified, already_linked, his_relationship is not None)

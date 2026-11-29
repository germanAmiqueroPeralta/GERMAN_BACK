from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...guardian_his_child.services.guardian_his_children_service import guardianHisChildService
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from ..repositories.guardian_repositories import guardianRepository
from .guardian_scope_service import pending_link_in_scope, scope_filters


async def get_pending_links(scope: TerritorialScope | None = None) -> list[dict]:
    filters = await scope_filters(scope)
    if filters is None:
        return await guardianRepository.get_pending_links()
    child_ids, his_documents = filters
    if not child_ids and not his_documents:
        return []
    return await guardianRepository.get_pending_links(child_ids, his_documents)


async def approve_pending_link(
    source: str, guardian_id: UUID, child_key: str, verified_by: UUID, scope: TerritorialScope | None = None
) -> bool:
    # Fuera del alcance territorial = "no hay un vinculo pendiente con esos datos" (spec 007).
    if not await pending_link_in_scope(source, child_key, scope):
        return False
    approved = await guardianRepository.approve_pending_link(source, guardian_id, child_key, verified_by)
    if approved:
        # El establecimiento verifico al padre: se le vinculan tambien sus otros hijos de HIS.
        await safe_sync_from_his(await guardianRepository.get_by_id(guardian_id), linked_by=verified_by, trusted=True)
    return approved


async def reject_pending_link(
    source: str, guardian_id: UUID, child_key: str, rejected_by: UUID | None = None, scope: TerritorialScope | None = None
) -> bool:
    if not await pending_link_in_scope(source, child_key, scope):
        return False
    rejected = await guardianRepository.reject_pending_link(source, guardian_id, child_key)
    if rejected and source == "his":
        # Rechazado a proposito: la vinculacion automatica desde HIS no lo vuelve a agregar.
        await guardianHisChildService.add_exclusion(guardian_id, child_key, rejected_by)
    return rejected

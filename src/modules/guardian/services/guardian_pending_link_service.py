from uuid import UUID

from ...guardian_his_child.services.guardian_his_children_service import guardianHisChildService
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from ..repositories.guardian_repositories import guardianRepository


async def get_pending_links() -> list[dict]:
    return await guardianRepository.get_pending_links()


async def approve_pending_link(source: str, guardian_id: UUID, child_key: str, verified_by: UUID) -> bool:
    approved = await guardianRepository.approve_pending_link(source, guardian_id, child_key, verified_by)
    if approved:
        # El establecimiento verifico al padre: se le vinculan tambien sus otros hijos de HIS.
        await safe_sync_from_his(await guardianRepository.get_by_id(guardian_id), linked_by=verified_by, trusted=True)
    return approved


async def reject_pending_link(source: str, guardian_id: UUID, child_key: str, rejected_by: UUID | None = None) -> bool:
    rejected = await guardianRepository.reject_pending_link(source, guardian_id, child_key)
    if rejected and source == "his":
        # Rechazado a proposito: la vinculacion automatica desde HIS no lo vuelve a agregar.
        await guardianHisChildService.add_exclusion(guardian_id, child_key, rejected_by)
    return rejected

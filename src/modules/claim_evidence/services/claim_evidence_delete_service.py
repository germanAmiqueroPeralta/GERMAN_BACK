from uuid import UUID

from ....core.logger.logger import logger
from ....core.security.territorial_scope import TerritorialScope
from ....core.storage.file_storage import delete_file
from ..repositories.claim_evidence_repositories import claimEvidenceRepository
from .claim_evidence_get_by_id_service import get_by_id


async def delete(claim_evidence_id: UUID, scope: TerritorialScope | None = None) -> str:
    if scope is not None and not scope.unrestricted and await get_by_id(claim_evidence_id, scope) is None:
        return "not_found"

    storage_path = await claimEvidenceRepository.delete(claim_evidence_id)

    if storage_path is None:
        return "not_found"

    try:
        await delete_file(storage_path)
    except Exception as err:
        logger.error(f"No se pudo borrar el archivo {storage_path}: {err}")

    return "deleted"

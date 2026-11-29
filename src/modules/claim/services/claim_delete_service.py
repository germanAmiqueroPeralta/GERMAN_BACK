from uuid import UUID

from ....core.logger.logger import logger
from ....core.security.territorial_scope import TerritorialScope
from ....core.storage.file_storage import delete_file
from ..repositories.claim_repositories import claimRepository
from .claim_get_by_id_service import get_by_id


async def delete(claim_id: UUID, scope: TerritorialScope | None = None) -> str:
    if scope is not None and not scope.unrestricted and await get_by_id(claim_id, scope) is None:
        return "not_found"

    storage_paths = await claimRepository.delete(claim_id)

    if storage_paths is None:
        return "not_found"

    for storage_path in storage_paths:
        try:
            await delete_file(storage_path)
        except Exception as err:
            logger.error(f"No se pudo borrar el archivo {storage_path}: {err}")

    return "deleted"

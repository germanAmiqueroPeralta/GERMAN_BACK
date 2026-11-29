from typing import Optional
from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..repositories.guardian_his_child_repositories import guardianHisChildRepository
from .guardian_his_child_scope_service import document_in_scope


async def delete(guardian_id: UUID, document_number: str, scope: Optional[TerritorialScope] = None) -> str:
    if not await document_in_scope(document_number, scope):
        return "not_found"
    return await guardianHisChildRepository.delete(guardian_id, document_number)

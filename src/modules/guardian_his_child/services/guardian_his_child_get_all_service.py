from typing import Optional
from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.guardian_his_child_domain import GuardianHisChild
from ..repositories.guardian_his_child_repositories import guardianHisChildRepository
from .guardian_his_child_scope_service import documents_filter


async def get_all(
    guardian_id: UUID | None, document_number: str | None, scope: Optional[TerritorialScope] = None
) -> list[GuardianHisChild]:
    documents = await documents_filter(scope)
    if documents == []:
        return []
    return await guardianHisChildRepository.get_all(guardian_id, document_number, documents)

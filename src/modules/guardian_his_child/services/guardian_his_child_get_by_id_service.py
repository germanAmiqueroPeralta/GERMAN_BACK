from typing import Optional
from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.guardian_his_child_domain import GuardianHisChild
from ..repositories.guardian_his_child_repositories import guardianHisChildRepository
from .guardian_his_child_scope_service import document_in_scope


async def get_by_id(
    guardian_id: UUID, document_number: str, scope: Optional[TerritorialScope] = None
) -> GuardianHisChild | None:
    """Un vinculo cuyo nino esta fuera del alcance territorial se trata como inexistente (404)."""
    if not await document_in_scope(document_number, scope):
        return None
    return next(iter(await guardianHisChildRepository.get_all(guardian_id, document_number)), None)

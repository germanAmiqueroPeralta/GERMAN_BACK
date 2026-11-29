from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ..domain.claim_domain import Claim
from ..repositories.claim_repositories import claimRepository
from .claim_scope_service import scope_filters


async def get_all(
    child_id: UUID | None,
    requester_user_id: UUID | None,
    status: str | None,
    his_document: str | None = None,
    scope: TerritorialScope | None = None,
) -> list[Claim]:
    filters = await scope_filters(scope)
    if filters is None:
        return await claimRepository.get_all(child_id, requester_user_id, status, his_document)
    child_ids, his_documents = filters
    if not child_ids and not his_documents:
        return []
    return await claimRepository.get_all(child_id, requester_user_id, status, his_document, child_ids, his_documents)

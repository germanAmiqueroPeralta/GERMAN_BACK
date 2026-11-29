from ....core.security.territorial_scope import TerritorialScope
from ..domain.guardian_domain import Guardian
from ..repositories.guardian_repositories import guardianRepository
from .guardian_scope_service import scope_filters


async def get_all(scope: TerritorialScope | None = None) -> list[Guardian]:
    filters = await scope_filters(scope)
    if filters is None:
        return await guardianRepository.get_all()
    child_ids, his_documents = filters
    if not child_ids and not his_documents:
        return []
    return await guardianRepository.get_all(child_ids, his_documents)

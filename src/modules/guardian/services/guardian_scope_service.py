"""Alcance territorial de los padres (spec 007): un padre es visible si tiene algun hijo en el territorio."""

from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ...his.services.his_service import hisService
from ..repositories.guardian_repositories import guardianRepository


async def scope_filters(scope: TerritorialScope | None) -> tuple[list[UUID], list[str]] | None:
    """(ids de ninos de SICNA, documentos de ninos de HIS) del alcance; None = toda la red."""
    if scope is None or scope.unrestricted:
        return None
    child_ids = await childService.ids_in_scope(scope) or []
    his_documents = await hisService.documents_in_scope(scope) or []
    return child_ids, his_documents


async def is_visible(guardian_id: UUID, scope: TerritorialScope | None) -> bool:
    filters = await scope_filters(scope)
    if filters is None:
        return True
    child_ids, his_documents = filters
    if not child_ids and not his_documents:
        return False
    return await guardianRepository.is_linked_to(guardian_id, child_ids, his_documents)


async def pending_link_in_scope(source: str, child_key: str, scope: TerritorialScope | None) -> bool:
    """El vinculo pendiente hereda el territorio del nino (SICNA por su establecimiento, HIS en vivo)."""
    if scope is None or scope.unrestricted:
        return True
    if source == "sicna":
        return await childService.get_by_id(UUID(child_key), scope) is not None
    return bool(await hisService.filter_documents([child_key], scope))

"""Alcance territorial de los reclamos (spec 007): un reclamo pertenece al territorio de su nino."""

from uuid import UUID

from ....core.security.territorial_scope import TerritorialScope
from ...child.services.children_service import childService
from ...his.services.his_service import hisService
from ..domain.claim_domain import Claim


async def scope_filters(scope: TerritorialScope | None) -> tuple[list[UUID], list[str]] | None:
    """(ids de ninos de SICNA, documentos de ninos de HIS) del alcance; None = toda la red."""
    if scope is None or scope.unrestricted:
        return None
    return (await childService.ids_in_scope(scope) or []), (await hisService.documents_in_scope(scope) or [])


async def his_child_in_scope(document: str, scope: TerritorialScope | None) -> bool:
    if scope is None or scope.unrestricted:
        return True
    return bool(await hisService.filter_documents([document], scope))


async def is_visible(claim: Claim, scope: TerritorialScope | None) -> bool:
    if scope is None or scope.unrestricted:
        return True
    if claim.child_id is not None:
        return await childService.get_by_id(claim.child_id, scope) is not None
    return bool(claim.his_document) and await his_child_in_scope(claim.his_document, scope)

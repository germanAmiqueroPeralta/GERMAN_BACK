"""Alcance territorial de los vinculos padre - nino de HIS (spec 007).

El vinculo hereda el territorio de su nino: el establecimiento del nino en HIS (Id_Establecimiento)
cruzado con el `his_id` de los establecimientos de SICNA. Las listas se filtran en PostgreSQL con los
documentos del ultimo calculo de cobertura; un documento puntual se comprueba con el dato en vivo de HIS.
"""

from typing import Optional

from ....core.security.territorial_scope import TerritorialScope
from ...his.services.his_service import hisService


async def documents_filter(scope: Optional[TerritorialScope]) -> Optional[list[str]]:
    """Documentos de los ninos de HIS del alcance; None = toda la red (admin o llamada interna)."""
    return await hisService.documents_in_scope(scope)


async def document_in_scope(document_number: str, scope: Optional[TerritorialScope]) -> bool:
    if scope is None or scope.unrestricted:
        return True
    return bool(await hisService.filter_documents([document_number], scope))

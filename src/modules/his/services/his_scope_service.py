"""Alcance territorial de los ninos de HIS-MINSA (spec 007).

Un nino de HIS pertenece al territorio de su establecimiento en HIS (Id_Establecimiento), cruzado con el
`his_id` de los establecimientos de SICNA. Para filtros masivos en PostgreSQL (reclamos, padres,
vinculos pendientes) se usa la copia de ese dato en his_coverage_children; para un documento puntual,
el dato en vivo de HIS.
"""

from typing import Optional

from ....core.security.territorial_scope import TerritorialScope
from ..repositories import his_coverage_repository as coverage_repo
from ..repositories import his_population_repository as population_repo


async def documents_in_scope(scope: Optional[TerritorialScope]) -> Optional[list[str]]:
    """Documentos de los ninos de HIS del alcance (segun el ultimo calculo de cobertura); None = toda la red."""
    if scope is None or scope.unrestricted:
        return None
    if not scope.his_facility_ids:
        return []
    return await coverage_repo.get_documents_by_facilities(scope.his_facility_filter)


async def filter_documents(documents: list[str], scope: Optional[TerritorialScope]) -> list[str]:
    """Deja solo los documentos cuyo establecimiento en HIS (en vivo) esta en el alcance. Sin alcance HIS no consulta HIS."""
    if scope is None or scope.unrestricted or not documents:
        return list(documents)
    if not scope.his_facility_ids:
        return []
    rows = await population_repo.get_children_by_documents(list(documents))
    return [d for d in documents if d in rows and scope.allows_his_facility(rows[d].get("Id_Establecimiento"))]

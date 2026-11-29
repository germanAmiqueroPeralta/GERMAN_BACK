"""Alcance territorial del usuario (spec 007): que micro redes y establecimientos puede ver.

- admin: toda la red (irrestricto).
- cualquier otro rol (health_staff): solo las micro redes asignadas en user_region y los
  establecimientos que dependen de ellas. Sin micro redes asignadas el alcance queda vacio
  (el control falla cerrado).

Solo usa la biblioteca estandar: los servicios lo reciben como parametro sin depender de FastAPI.
Los repositorios usan `facility_filter` / `his_facility_filter`: None significa "sin filtro".
"""

from dataclasses import dataclass
from typing import Iterable, Optional
from uuid import UUID

UNRESTRICTED_ROLES = frozenset({"admin"})


@dataclass(frozen=True)
class TerritorialScope:
    unrestricted: bool = False
    region_ids: frozenset[UUID] = frozenset()
    facility_ids: frozenset[UUID] = frozenset()
    his_facility_ids: frozenset[int] = frozenset()

    @classmethod
    def everything(cls) -> "TerritorialScope":
        return cls(unrestricted=True)

    @classmethod
    def nothing(cls) -> "TerritorialScope":
        return cls()

    @property
    def is_empty(self) -> bool:
        """Usuario restringido sin micro redes asignadas."""
        return not self.unrestricted and not self.region_ids

    @property
    def facility_filter(self) -> Optional[list[UUID]]:
        return None if self.unrestricted else sorted(self.facility_ids, key=str)

    @property
    def his_facility_filter(self) -> Optional[list[int]]:
        return None if self.unrestricted else sorted(self.his_facility_ids)

    def allows_facility(self, facility_id: Optional[UUID]) -> bool:
        return self.unrestricted or (facility_id is not None and facility_id in self.facility_ids)

    def allows_his_facility(self, his_facility_id: Optional[int]) -> bool:
        return self.unrestricted or (his_facility_id is not None and his_facility_id in self.his_facility_ids)


def build_scope(role_name: Optional[str], region_ids: Iterable[UUID], facilities: Iterable) -> TerritorialScope:
    """Arma el alcance. `facilities`: objetos con `id`, `region_id` y `his_id` (HealthFacility)."""
    if role_name in UNRESTRICTED_ROLES:
        return TerritorialScope.everything()

    regions = frozenset(region_ids)
    if not regions:
        return TerritorialScope.nothing()

    own = [f for f in facilities if f.region_id in regions]
    return TerritorialScope(
        unrestricted=False,
        region_ids=regions,
        facility_ids=frozenset(f.id for f in own),
        his_facility_ids=frozenset(f.his_id for f in own if f.his_id is not None),
    )


def scope_or_all(scope: Optional[TerritorialScope]) -> TerritorialScope:
    """Llamadas internas (portal, validaciones) no pasan alcance: equivalen a toda la red."""
    return scope if scope is not None else TerritorialScope.everything()

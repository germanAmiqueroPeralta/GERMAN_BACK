from ..domain.care_package_domain import CarePackage
from ..repositories.care_package_repositories import carePackageRepository


async def get_all(include_inactive: bool = False) -> list[CarePackage]:
    """Paquetes activos; con include_inactive=True tambien los desactivados (para reactivarlos)."""
    return await carePackageRepository.get_all(include_inactive)

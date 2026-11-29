from ...care_package.services.care_packages_service import carePackageService
from ..domain.care_service_domain import CareService
from ..domain.care_service_errors import CareServiceValidationError


async def validate_care_service(care_service: CareService, check_package: bool) -> None:
    """Valida el rango de edad y el paquete de la prestacion.

    `check_package` indica que el paquete es nuevo para la prestacion (alta o cambio de paquete):
    entonces debe estar activo. El rango de la prestacion se compara siempre con el de su paquete.
    """
    if care_service.min_age_days > care_service.max_age_days:
        raise CareServiceValidationError("min_age_days no puede ser mayor que max_age_days")

    care_package = await carePackageService.get_by_id(care_service.package_id)

    if care_package is None:
        raise CareServiceValidationError("El package_id indicado no existe")

    if check_package and not care_package.active:
        raise CareServiceValidationError("El paquete de atencion indicado esta inactivo")

    if care_service.min_age_days < care_package.min_age_days or care_service.max_age_days > care_package.max_age_days:
        raise CareServiceValidationError(
            f"El rango de edad de la prestacion ({care_service.min_age_days}-{care_service.max_age_days} dias) "
            f"debe estar dentro del rango de su paquete ({care_package.min_age_days}-{care_package.max_age_days} dias)"
        )

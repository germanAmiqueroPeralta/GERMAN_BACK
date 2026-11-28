from ..domain.his_domain import HisChildOfGuardian, HisGuardian
from ..repositories.his_repositories import hisRepository


async def guardians_of(document_numbers: list[str]) -> dict[str, list[HisGuardian]]:
    """Madre, padre o apoderados de cada nino segun HIS ({} si la BD no tiene esas tablas)."""
    return await hisRepository.get_guardians_of_children(document_numbers)


async def children_of(guardian_document: str) -> list[HisChildOfGuardian]:
    """Hijos que HIS asocia al DNI de un adulto ([] si la BD no tiene esas tablas)."""
    return await hisRepository.get_children_of_guardian(guardian_document)


async def confirm_guardian(guardian_document: str, child_document: str) -> HisGuardian | None:
    """El adulto con ese DNI figura en HIS como madre, padre o apoderado del nino? Devuelve su registro o None."""
    guardians = (await guardians_of([child_document])).get(child_document.strip(), [])
    return next((g for g in guardians if g.document_number == guardian_document.strip()), None)

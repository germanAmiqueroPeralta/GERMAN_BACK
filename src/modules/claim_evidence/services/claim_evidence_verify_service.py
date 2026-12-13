import hashlib

from ....core.logger.logger import logger
from ....core.storage.file_storage import read_file
from ..domain.claim_evidence_domain import ClaimEvidence
from ..domain.claim_evidence_errors import ClaimEvidenceIntegrityError
from ..repositories.claim_evidence_repositories import claimEvidenceRepository


async def verified_content(evidence: ClaimEvidence) -> bytes:
    """Contenido de la evidencia (disco local o S3) tras comprobar su SHA-256; FileNotFoundError si falta."""
    content = await read_file(evidence.storage_path)
    actual = hashlib.sha256(content).hexdigest()

    if evidence.sha256 is None:
        await claimEvidenceRepository.set_sha256(evidence.id, actual)
        return content

    if actual != evidence.sha256:
        logger.error(f"Evidencia {evidence.id} alterada: SHA-256 esperado {evidence.sha256}, encontrado {actual}")
        raise ClaimEvidenceIntegrityError(
            "El archivo de la evidencia fue modificado en el servidor (el SHA-256 no coincide): no se entrega"
        )

    return content

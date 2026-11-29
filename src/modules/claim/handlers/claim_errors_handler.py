from asyncpg.exceptions import CheckViolationError, ForeignKeyViolationError

from ....core.http.error import error


def foreign_key_violation_error(err: ForeignKeyViolationError):
    if err.constraint_name == "claims_service_id_fkey":
        return error(400, "El service_id indicado no existe", err)
    if err.constraint_name == "claims_health_facility_id_fkey":
        return error(400, "El health_facility_id indicado no existe", err)
    if err.constraint_name == "claims_child_id_fkey":
        return error(400, "El child_id indicado no existe", err)
    return error(400, "El usuario indicado no existe", err)


def check_violation_error(err: CheckViolationError):
    """Guardas de la BD (trigger trg_claims_transition, migracion 015) si el servicio se salto la regla."""
    if err.constraint_name == "claims_message_immutable":
        return error(400, "El mensaje del reclamo es del padre y no se puede modificar", err)
    if err.constraint_name == "claims_closed_response":
        return error(400, "No se puede modificar la respuesta de un reclamo cerrado", err)
    if err.constraint_name == "claims_response_required":
        return error(400, "Para resolver o rechazar un reclamo debe enviar response", err)
    return error(400, "Cambio de estado del reclamo no permitido", err)

-- Maquina de estados de los reclamos (spec 005, FR-011/FR-012), reforzada en la base.
-- El servicio (claim_validate_service.validate_review) ya valida estas reglas; el trigger cubre
-- las escrituras concurrentes (dos revisiones a la vez) y cualquier UPDATE que se salte el servicio.
-- 1) Transiciones permitidas: pending -> in_review | resolved | rejected; in_review -> resolved | rejected.
--    resolved y rejected son finales (no se reabren ni cambian de estado ni de respuesta).
-- 2) El mensaje del padre (message) no se modifica.
-- 3) Pasar a resolved o rejected exige una respuesta no vacia (solo al cambiar de estado, para no
--    bloquear ediciones de reclamos cerrados anteriores a esta regla).
-- Idempotente: CREATE OR REPLACE + DROP TRIGGER IF EXISTS. No requiere cambios en init.sql
-- (scripts/migrate.py aplica init.sql y luego todas las migraciones en orden).
-- Los errores se lanzan como check_violation con un nombre de restriccion fijo; el backend los
-- traduce a 400 (claim_errors_handler.check_violation_error).
BEGIN;

CREATE OR REPLACE FUNCTION check_claim_update()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.message IS DISTINCT FROM OLD.message THEN
        RAISE EXCEPTION 'The claim message cannot be changed'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'claims_message_immutable';
    END IF;

    IF OLD.status IN ('resolved', 'rejected') AND NEW.response IS DISTINCT FROM OLD.response THEN
        RAISE EXCEPTION 'The response of a closed claim cannot be changed'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'claims_closed_response';
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'pending' AND NEW.status IN ('in_review', 'resolved', 'rejected'))
        OR (OLD.status = 'in_review' AND NEW.status IN ('resolved', 'rejected'))
    ) THEN
        RAISE EXCEPTION 'Claim status transition % -> % is not allowed', OLD.status, NEW.status
            USING ERRCODE = 'check_violation', CONSTRAINT = 'claims_status_transition';
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status
       AND NEW.status IN ('resolved', 'rejected')
       AND coalesce(btrim(NEW.response), '') = '' THEN
        RAISE EXCEPTION 'A resolved or rejected claim requires a response'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'claims_response_required';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_claims_transition ON claims;
CREATE TRIGGER trg_claims_transition
BEFORE UPDATE ON claims
FOR EACH ROW EXECUTE FUNCTION check_claim_update();

COMMIT;

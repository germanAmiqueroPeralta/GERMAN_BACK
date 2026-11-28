-- Los hijos que HIS asocia al DNI de un padre se vinculan solos (guardian_his_child_sync_service.py).
-- Si el personal desvincula a uno a proposito (o rechaza el vinculo), queda anotado aqui para que
-- la vinculacion automatica no lo vuelva a agregar. Vincularlo a mano borra la exclusion.
BEGIN;

CREATE TABLE IF NOT EXISTS guardian_his_exclusions (
    guardian_id UUID NOT NULL REFERENCES guardians(id) ON DELETE CASCADE,
    document_number VARCHAR(15) NOT NULL,
    excluded_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guardian_id, document_number)
);

DROP TRIGGER IF EXISTS trg_audit_guardian_his_exclusions ON guardian_his_exclusions;
CREATE TRIGGER trg_audit_guardian_his_exclusions
AFTER INSERT OR UPDATE OR DELETE ON guardian_his_exclusions
FOR EACH ROW EXECUTE FUNCTION audit_changes('guardian_id', 'document_number');

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sicna_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON guardian_his_exclusions TO sicna_app;
    END IF;
END;
$$;

COMMIT;

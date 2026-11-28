-- Reclamos tambien por ninos de HIS-MINSA: los ninos ya no se crean en SICNA, se leen de HIS.
-- Un reclamo es de un nino de SICNA (child_id) o de un nino de HIS (his_document = su DNI/CNV).
BEGIN;

ALTER TABLE claims ALTER COLUMN child_id DROP NOT NULL;
ALTER TABLE claims ADD COLUMN IF NOT EXISTS his_document VARCHAR(15);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'claims_child_source_check') THEN
        ALTER TABLE claims ADD CONSTRAINT claims_child_source_check
            CHECK (child_id IS NOT NULL OR his_document ~ '^[0-9]{8}$');
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS idx_claims_his_document ON claims (his_document) WHERE his_document IS NOT NULL;

COMMIT;

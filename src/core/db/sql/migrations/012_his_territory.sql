-- Territorio sincronizado con el catalogo de establecimientos de HIS-MINSA (MAESTRO_HIS_ESTABLECIMIENTO).
-- Cada micro red y establecimiento queda unido a su codigo de HIS, asi una sincronizacion posterior lo
-- actualiza (o lo desactiva si sale de HIS) en vez de duplicarlo. Los que no vienen de HIS quedan en NULL.
BEGIN;

ALTER TABLE regions ADD COLUMN IF NOT EXISTS his_code VARCHAR(30);
CREATE UNIQUE INDEX IF NOT EXISTS uq_regions_his_code ON regions (his_code) WHERE his_code IS NOT NULL;

ALTER TABLE health_facilities ADD COLUMN IF NOT EXISTS his_id INT;
ALTER TABLE health_facilities ADD COLUMN IF NOT EXISTS renipress VARCHAR(20);
CREATE UNIQUE INDEX IF NOT EXISTS uq_health_facilities_his_id ON health_facilities (his_id) WHERE his_id IS NOT NULL;

COMMIT;

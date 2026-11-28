-- Cobertura CRED de los ninos de HIS-MINSA, calculada periodicamente por el backend
-- (src/modules/his/services/his_coverage_service.py) para las Estadisticas y la lista de ninos.
-- Solo guarda lo minimo para filtrar y sumar: documento, fecha de nacimiento, establecimiento y
-- los conteos de prestaciones. Nombres, padres y atenciones se siguen leyendo en vivo del HIS.
-- Son datos derivados que se reemplazan en cada calculo: no llevan trigger de auditoria.
BEGIN;

CREATE TABLE IF NOT EXISTS his_coverage_runs (
    id SERIAL PRIMARY KEY,
    source VARCHAR(200) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    status VARCHAR(20) NOT NULL DEFAULT 'running',
    children INT NOT NULL DEFAULT 0,
    attentions INT NOT NULL DEFAULT 0,
    error TEXT,
    CONSTRAINT his_coverage_runs_status_check CHECK (status IN ('running', 'ok', 'error'))
);

CREATE TABLE IF NOT EXISTS his_coverage_children (
    document_number VARCHAR(15) PRIMARY KEY,
    document_type VARCHAR(5) NOT NULL,
    birth_date DATE NOT NULL,
    gender VARCHAR(1),
    birth_condition VARCHAR(30) NOT NULL,
    facility_id INT,
    facility_name VARCHAR(250),
    micro_red VARCHAR(250),
    red VARCHAR(250),
    attentions INT NOT NULL DEFAULT 0,
    last_attention DATE,
    due INT NOT NULL DEFAULT 0,
    done INT NOT NULL DEFAULT 0,
    overdue INT NOT NULL DEFAULT 0,
    coverage INT NOT NULL DEFAULT 0,
    level VARCHAR(10) NOT NULL,
    CONSTRAINT his_coverage_children_level_check CHECK (level IN ('ok', 'late', 'critical', 'pending'))
);

CREATE INDEX IF NOT EXISTS idx_his_coverage_children_facility ON his_coverage_children (facility_id);
CREATE INDEX IF NOT EXISTS idx_his_coverage_children_micro_red ON his_coverage_children (micro_red);
CREATE INDEX IF NOT EXISTS idx_his_coverage_children_level ON his_coverage_children (level, coverage);

-- Prestaciones de cada nino agrupadas por paquete (para filtrar Estadisticas por paquete).
CREATE TABLE IF NOT EXISTS his_coverage_packages (
    document_number VARCHAR(15) NOT NULL REFERENCES his_coverage_children (document_number) ON DELETE CASCADE,
    package_id UUID NOT NULL,
    due INT NOT NULL,
    done INT NOT NULL,
    overdue INT NOT NULL,
    PRIMARY KEY (document_number, package_id)
);

CREATE INDEX IF NOT EXISTS idx_his_coverage_packages_package ON his_coverage_packages (package_id);

-- Totales por establecimiento y prestacion (detalle de un paquete en Estadisticas).
CREATE TABLE IF NOT EXISTS his_coverage_services (
    facility_id INT NOT NULL,
    service_id UUID NOT NULL,
    children INT NOT NULL,
    due INT NOT NULL,
    done INT NOT NULL,
    overdue INT NOT NULL,
    PRIMARY KEY (facility_id, service_id)
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sicna_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON his_coverage_runs, his_coverage_children, his_coverage_packages, his_coverage_services TO sicna_app;
        GRANT USAGE, SELECT ON SEQUENCE his_coverage_runs_id_seq TO sicna_app;
    END IF;
END;
$$;

COMMIT;

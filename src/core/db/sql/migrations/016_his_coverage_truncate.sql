-- El recalculo de cobertura CRED (his_coverage_repository.replace_snapshot) vacia las tablas con
-- TRUNCATE antes de copiar el nuevo calculo. La migracion 009 solo dio SELECT/INSERT/UPDATE/DELETE al rol
-- de la aplicacion, asi que con sicna_app (permisos minimos, como en produccion) el recalculo fallaba con
-- "permission denied for table his_coverage_packages". En desarrollo no se notaba porque la app usaba
-- el usuario postgres. Detectado en el primer despliegue en AWS (spec 008).
-- Idempotente: GRANT repetido no tiene efecto. No requiere cambios en init.sql.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sicna_app') THEN
        GRANT TRUNCATE ON his_coverage_children, his_coverage_packages, his_coverage_services TO sicna_app;
    END IF;
END;
$$;

COMMIT;

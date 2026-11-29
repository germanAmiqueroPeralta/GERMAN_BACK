-- Integridad del catalogo de permisos y de prestaciones.
-- 1) Un permiso asignado a algun rol ya no se borra en cascada: la base lo rechaza (ON DELETE RESTRICT)
--    y el backend responde 409 (permiso en uso). Antes, borrar un permiso quitaba en silencio ese
--    acceso a todos los roles que lo tenian.
-- 2) El grupo por defecto de una prestacion es 'DIRECTO', el mismo del dominio (DEFAULT_GROUP_NAME)
--    y del catalogo sembrado (antes la columna decia 'DIRECT').
BEGIN;

DO $$
DECLARE
    fk RECORD;
BEGIN
    FOR fk IN
        SELECT c.conname
        FROM pg_constraint c
        WHERE c.conrelid = 'role_permission'::regclass
          AND c.confrelid = 'permissions'::regclass
          AND c.contype = 'f'
          AND c.confdeltype <> 'r'
    LOOP
        EXECUTE format('ALTER TABLE role_permission DROP CONSTRAINT %I', fk.conname);
    END LOOP;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint c
        WHERE c.conrelid = 'role_permission'::regclass
          AND c.confrelid = 'permissions'::regclass
          AND c.contype = 'f'
    ) THEN
        ALTER TABLE role_permission
            ADD CONSTRAINT role_permission_permission_id_fkey
            FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE RESTRICT;
    END IF;
END;
$$;

ALTER TABLE care_services ALTER COLUMN group_name SET DEFAULT 'DIRECTO';

COMMIT;

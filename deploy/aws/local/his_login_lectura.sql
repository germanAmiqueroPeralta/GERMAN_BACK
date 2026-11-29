-- Login de SOLO LECTURA para la simulacion local (Principio I). Lo ejecuta simular.ps1 con
-- autenticacion de Windows (requiere ser sysadmin del SQL Server local) asi:
--   sqlcmd -S . -E -C -b -i his_login_lectura.sql
-- La contrasena llega por la variable de entorno SICNA_HIS_RO_PASSWORD (sqlcmd la expone como
-- $(SICNA_HIS_RO_PASSWORD)), nunca en la linea de comandos.
SET NOCOUNT ON;
DECLARE @login sysname = N'sicna_his_ro', @pwd nvarchar(256) = N'$(SICNA_HIS_RO_PASSWORD)', @sql nvarchar(max);

IF DB_ID(N'BDHIS_PRUEBA') IS NULL
BEGIN
    RAISERROR(N'No existe BDHIS_PRUEBA en esta instancia', 16, 1);
    RETURN;
END

IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = @login)
    SET @sql = N'ALTER LOGIN ' + QUOTENAME(@login) + N' WITH PASSWORD = ' + QUOTENAME(@pwd, '''') + N', CHECK_POLICY = ON; ALTER LOGIN ' + QUOTENAME(@login) + N' ENABLE;';
ELSE
    SET @sql = N'CREATE LOGIN ' + QUOTENAME(@login) + N' WITH PASSWORD = ' + QUOTENAME(@pwd, '''') + N', DEFAULT_DATABASE = [BDHIS_PRUEBA], CHECK_POLICY = ON, CHECK_EXPIRATION = OFF;';
EXEC (@sql);
GO

USE [BDHIS_PRUEBA];
SET NOCOUNT ON;
DECLARE @login sysname = N'sicna_his_ro', @sql nvarchar(max), @role sysname;
IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = @login)
    SET @sql = N'ALTER USER ' + QUOTENAME(@login) + N' WITH LOGIN = ' + QUOTENAME(@login) + N';';
ELSE
    SET @sql = N'CREATE USER ' + QUOTENAME(@login) + N' FOR LOGIN ' + QUOTENAME(@login) + N';';
EXEC (@sql);

DECLARE roles CURSOR LOCAL FAST_FORWARD FOR
    SELECT r.name FROM sys.database_role_members m
    JOIN sys.database_principals r ON r.principal_id = m.role_principal_id
    JOIN sys.database_principals u ON u.principal_id = m.member_principal_id
    WHERE u.name = @login AND r.name <> 'db_datareader';
OPEN roles;
FETCH NEXT FROM roles INTO @role;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @sql = N'ALTER ROLE ' + QUOTENAME(@role) + N' DROP MEMBER ' + QUOTENAME(@login) + N';';
    EXEC (@sql);
    FETCH NEXT FROM roles INTO @role;
END
CLOSE roles; DEALLOCATE roles;
ALTER ROLE [db_datareader] ADD MEMBER [sicna_his_ro];

-- Verificacion como el propio login.
EXECUTE AS LOGIN = N'sicna_his_ro';
DECLARE @escribe int = ISNULL(HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'INSERT'), 0)
    + ISNULL(HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'UPDATE'), 0)
    + ISNULL(HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'DELETE'), 0)
    + ISNULL(HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE TABLE'), 0)
    + ISNULL(HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'EXECUTE'), 0)
    + ISNULL(IS_SRVROLEMEMBER('sysadmin'), 0);
DECLARE @lee int = HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'SELECT');
REVERT;
IF @lee <> 1 OR @escribe <> 0
    RAISERROR(N'sicna_his_ro NO es de solo lectura', 16, 1);
ELSE
    PRINT N'OK: sicna_his_ro solo puede leer BDHIS_PRUEBA (db_datareader)';
GO

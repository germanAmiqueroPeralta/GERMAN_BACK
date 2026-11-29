"""Tareas de administrador sobre la RDS SQL Server del HIS de prueba (NO es codigo de la app).

Corre dentro de la imagen de srs-back (pymssql) conectado con el usuario maestro de RDS. La app
NUNCA usa este usuario: se conecta con el login de solo lectura que crea `login-lectura` (Principio I).

  python mssql_admin.py restaurar --db BDHIS_PRUEBA --s3-arn arn:aws:s3:::bucket/his/BDHIS_PRUEBA.bak
  python mssql_admin.py login-lectura --db BDHIS_PRUEBA --login sicna_his_ro

Variables: MSSQL_HOST, MSSQL_PORT (1433), MSSQL_ADMIN_USER, MSSQL_ADMIN_PASSWORD y, para
login-lectura, MSSQL_APP_PASSWORD. Nunca imprime contrasenas.
"""

import argparse
import os
import sys
import time

import pymssql

FINAL_OK = "SUCCESS"
FINAL_ERROR = ("ERROR", "CANCELLED")


def env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        print(f"Falta la variable {name}", file=sys.stderr)
        sys.exit(2)
    return value


def connect(user: str, password: str, database: str = "master"):
    return pymssql.connect(
        server=env("MSSQL_HOST"),
        port=os.environ.get("MSSQL_PORT", "1433"),
        user=user,
        password=password,
        database=database,
        login_timeout=15,
        timeout=120,
        charset="UTF-8",
        as_dict=True,
        autocommit=True,
        encryption="require",
    )


def admin(database: str = "master"):
    return connect(env("MSSQL_ADMIN_USER"), env("MSSQL_ADMIN_PASSWORD"), database)


def database_exists(cur, name: str) -> bool:
    cur.execute("SELECT state_desc FROM sys.databases WHERE name = %s", (name,))
    row = cur.fetchone()
    if row:
        print(f"La base {name} ya existe (estado {row['state_desc']})")
    return row is not None


def restore(args) -> int:
    conn = admin()
    cur = conn.cursor()
    if database_exists(cur, args.db):
        print("No se restaura de nuevo (rds_restore_database exige que la base no exista).")
        return 0
    cur.execute(
        "EXEC msdb.dbo.rds_restore_database @restore_db_name = %s, @s3_arn_to_restore_from = %s",
        (args.db, args.s3_arn),
    )
    while cur.nextset():
        pass
    print(f"Restauracion de {args.db} iniciada desde {args.s3_arn}")
    deadline = time.monotonic() + args.timeout
    last = None
    while time.monotonic() < deadline:
        time.sleep(15)
        cur.execute("EXEC msdb.dbo.rds_task_status @db_name = %s", (args.db,))
        rows = [r for r in cur.fetchall() if (r.get("task_type") or "").startswith("RESTORE")]
        if not rows:
            continue
        task = max(rows, key=lambda r: r["task_id"])
        state = f"{task['lifecycle']} {task.get('% complete', '')}%"
        if state != last:
            print(f"  tarea {task['task_id']}: {state}")
            last = state
        if task["lifecycle"] == FINAL_OK:
            print(f"BDHIS_PRUEBA restaurada en la RDS ({args.db}).")
            return 0
        if task["lifecycle"] in FINAL_ERROR:
            info = (task.get("task_info") or "").strip()
            print(f"La restauracion fallo: {info[-1500:]}", file=sys.stderr)
            return 1
    print("Tiempo de espera agotado; revisa con rds_task_status", file=sys.stderr)
    return 1


LOGIN_SQL = """
DECLARE @login sysname = %s, @pwd nvarchar(256) = %s, @db sysname = %s, @sql nvarchar(max);
IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = @login)
    SET @sql = N'ALTER LOGIN ' + QUOTENAME(@login) + N' WITH PASSWORD = ' + QUOTENAME(@pwd, '''') + N', CHECK_POLICY = ON;'
        + N' ALTER LOGIN ' + QUOTENAME(@login) + N' ENABLE;';
ELSE
    SET @sql = N'CREATE LOGIN ' + QUOTENAME(@login) + N' WITH PASSWORD = ' + QUOTENAME(@pwd, '''')
        + N', DEFAULT_DATABASE = ' + QUOTENAME(@db) + N', CHECK_POLICY = ON, CHECK_EXPIRATION = OFF;';
EXEC (@sql);
"""

USER_SQL = """
DECLARE @login sysname = %s, @sql nvarchar(max);
IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = @login)
    SET @sql = N'ALTER USER ' + QUOTENAME(@login) + N' WITH LOGIN = ' + QUOTENAME(@login) + N';';
ELSE
    SET @sql = N'CREATE USER ' + QUOTENAME(@login) + N' FOR LOGIN ' + QUOTENAME(@login) + N';';
EXEC (@sql);
-- Solo lectura: fuera de cualquier rol con escritura, dentro de db_datareader.
DECLARE @role sysname;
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
SET @sql = N'ALTER ROLE [db_datareader] ADD MEMBER ' + QUOTENAME(@login) + N';';
EXEC (@sql);
"""


def read_only_login(args) -> int:
    password = env("MSSQL_APP_PASSWORD")
    conn = admin()
    cur = conn.cursor()
    if not database_exists(cur, args.db):
        print(f"La base {args.db} no existe: restaurala primero", file=sys.stderr)
        return 1
    cur.execute(LOGIN_SQL, (args.login, password, args.db))
    conn.close()

    conn = admin(args.db)
    cur = conn.cursor()
    cur.execute(USER_SQL, (args.login,))
    conn.close()
    print(f"login {args.login}: miembro solo de db_datareader en {args.db}")

    # Verificacion conectado como el login de solo lectura.
    conn = connect(args.login, password, args.db)
    cur = conn.cursor()
    cur.execute(
        "SELECT HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'SELECT') AS lee,"
        " HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'INSERT') AS inserta,"
        " HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'UPDATE') AS actualiza,"
        " HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'DELETE') AS borra,"
        " HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE TABLE') AS crea,"
        " HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'EXECUTE') AS ejecuta,"
        " IS_SRVROLEMEMBER('sysadmin') AS sysadmin,"
        " (SELECT COUNT(*) FROM sys.tables) AS tablas"
    )
    row = cur.fetchone()
    conn.close()
    print(f"verificacion: {row}")
    if row["lee"] != 1 or any(row[k] for k in ("inserta", "actualiza", "borra", "crea", "ejecuta", "sysadmin")):
        print("El login NO es de solo lectura: revisa los permisos", file=sys.stderr)
        return 1
    print("OK: el login solo puede leer.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("restaurar")
    r.add_argument("--db", required=True)
    r.add_argument("--s3-arn", required=True)
    r.add_argument("--timeout", type=int, default=3000)
    login = sub.add_parser("login-lectura")
    login.add_argument("--db", required=True)
    login.add_argument("--login", required=True)
    args = parser.parse_args()
    return restore(args) if args.cmd == "restaurar" else read_only_login(args)


if __name__ == "__main__":
    sys.exit(main())

"""Restaura BDHIS_PRUEBA desde un .bak en el contenedor SQL Server 2025 Express (NO es codigo de la app).

Complementa a deploy/aws/compose/tools/mssql_admin.py (que restaura en RDS con rds_restore_database y crea
el login de solo lectura). Aqui SQL Server corre en un contenedor de la misma instancia, asi que se usa
RESTORE DATABASE ... FROM DISK ... WITH MOVE. Corre dentro de la imagen de srs-back (pymssql) conectado
como sa; la app NUNCA usa sa (se conecta con sicna_his_ro, Principio I).

  python mssql_restaurar.py restaurar --db BDHIS_PRUEBA --bak /carga/BDHIS_PRUEBA.bak
  python mssql_restaurar.py verificar-lectura --db BDHIS_PRUEBA --login sicna_his_ro

Variables: MSSQL_HOST, MSSQL_PORT (1433), MSSQL_ADMIN_USER, MSSQL_ADMIN_PASSWORD (restaurar) y
MSSQL_APP_PASSWORD (verificar-lectura). Nunca imprime contrasenas.
`restaurar` es idempotente: si la base ya existe no hace nada (salvo --reemplazar).
`verificar-lectura` INTENTA escribir como el login de solo lectura y exige que SQL Server lo rechace.
"""

import argparse
import os
import re
import sys

import pymssql

DATA_DIR = "/var/opt/mssql/data"


def env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        print(f"Falta la variable {name}", file=sys.stderr)
        sys.exit(2)
    return value


def connect(user: str | None = None, password: str | None = None, database: str = "master"):
    return pymssql.connect(
        server=env("MSSQL_HOST"),
        port=os.environ.get("MSSQL_PORT", "1433"),
        user=user or env("MSSQL_ADMIN_USER"),
        password=password or env("MSSQL_ADMIN_PASSWORD"),
        database=database,
        login_timeout=15,
        timeout=1800,
        charset="UTF-8",
        as_dict=True,
        autocommit=True,
        encryption="require",
    )


def drain(cur) -> None:
    while cur.nextset():
        pass


def restore(args) -> int:
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT state_desc FROM sys.databases WHERE name = %s", (args.db,))
    row = cur.fetchone()
    if row and not args.reemplazar:
        print(f"La base {args.db} ya existe (estado {row['state_desc']}): no se restaura de nuevo.")
        return 0

    cur.execute("RESTORE FILELISTONLY FROM DISK = %s", (args.bak,))
    files = cur.fetchall()
    drain(cur)
    if not files:
        print(f"El respaldo {args.bak} no tiene archivos", file=sys.stderr)
        return 1
    moves = []
    params: list[str] = [args.bak]
    for i, f in enumerate(files):
        ext = ".ldf" if f["Type"] == "L" else (".mdf" if i == 0 else f"_{i}.ndf")
        moves.append("MOVE %s TO %s")
        params += [f["LogicalName"], f"{DATA_DIR}/{args.db}{ext}"]
    # El nombre de la base va validado arriba (solo letras, digitos y _); el resto, parametrizado.
    sql = (
        f"RESTORE DATABASE [{args.db}] FROM DISK = %s WITH "
        + ", ".join(moves)
        + (", REPLACE" if args.reemplazar else "")
        + ", RECOVERY, STATS = 25"
    )
    print(f"Restaurando {args.db} desde {args.bak} ({len(files)} archivos)...")
    cur.execute(sql, tuple(params))
    drain(cur)

    cur.execute(
        "SELECT state_desc, compatibility_level FROM sys.databases WHERE name = %s", (args.db,)
    )
    row = cur.fetchone()
    conn.close()
    if not row or row["state_desc"] != "ONLINE":
        print(f"La base {args.db} no quedo ONLINE: {row}", file=sys.stderr)
        return 1
    print(f"{args.db} restaurada: ONLINE, nivel de compatibilidad {row['compatibility_level']}.")
    return 0


# Intentos de escritura que DEBEN fallar con el login de solo lectura. Ninguno cambia datos aunque se
# permitiera: CREATE TABLE crearia una tabla vacia (se borraria enseguida) y DELETE TOP (0) no borra filas.
WRITE_PROBES = (
    ("CREATE TABLE", "CREATE TABLE dbo.sicna_prueba_escritura (i int)"),
    ("DELETE", "DELETE TOP (0) FROM {table}"),
    ("UPDATE", "UPDATE TOP (0) {table} SET {column} = {column}"),
)


def verify_read_only(args) -> int:
    conn = connect(args.login, env("MSSQL_APP_PASSWORD"), args.db)
    cur = conn.cursor()
    cur.execute(
        "SELECT TOP 1 QUOTENAME(s.name) + '.' + QUOTENAME(t.name) AS tabla, QUOTENAME(c.name) AS columna"
        " FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id"
        " JOIN sys.columns c ON c.object_id = t.object_id AND c.is_computed = 0 AND c.is_identity = 0"
        " AND TYPE_NAME(c.system_type_id) NOT IN ('timestamp', 'rowversion') ORDER BY t.name, c.column_id"
    )
    target = cur.fetchone()
    cur.execute("SELECT COUNT(*) AS n FROM sys.tables")
    tables = cur.fetchone()["n"]
    print(f"lectura: {tables} tablas visibles para {args.login}")
    failures = []
    for name, template in WRITE_PROBES:
        if "{table}" in template and not target:
            continue
        sql = template.format(table=target["tabla"], column=target["columna"]) if target else template
        try:
            cur.execute(sql)
            failures.append(name)
            if name == "CREATE TABLE":
                cur.execute("DROP TABLE dbo.sicna_prueba_escritura")
        except pymssql.Error as err:
            code = err.args[0] if err.args else "?"
            print(f"  {name}: rechazado por SQL Server (error {code})")
    conn.close()
    if failures or tables == 0:
        print(f"El login {args.login} NO es de solo lectura o no lee: {failures or 'sin tablas'}", file=sys.stderr)
        return 1
    print("OK: el login lee y SQL Server rechaza toda escritura.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("restaurar")
    r.add_argument("--db", required=True)
    r.add_argument("--bak", required=True)
    r.add_argument("--reemplazar", action="store_true", help="restaura aunque la base exista (WITH REPLACE)")
    v = sub.add_parser("verificar-lectura")
    v.add_argument("--db", required=True)
    v.add_argument("--login", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_]{1,100}", args.db):
        print("Nombre de base invalido", file=sys.stderr)
        return 2
    return restore(args) if args.cmd == "restaurar" else verify_read_only(args)


if __name__ == "__main__":
    sys.exit(main())

"""El rol de la aplicacion (sicna_app, permisos minimos) debe tener permiso para cada TRUNCATE del codigo.

En desarrollo la app suele usar el usuario postgres y estos errores no se ven; en produccion (AWS) el
recalculo de cobertura fallo con "permission denied for table his_coverage_packages" (migracion 016).
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
SQL = SRC / "core" / "db" / "sql"


def truncated_tables() -> set[str]:
    tables: set[str] = set()
    for path in (SRC / "modules").rglob("*.py"):
        for match in re.finditer(r"TRUNCATE\s+(?:TABLE\s+)?([a-z_][a-z0-9_,\s]*)", path.read_text(encoding="utf-8"), re.I):
            tables.update(t.strip().lower() for t in match.group(1).split(",") if t.strip())
    return tables


def tables_with_truncate_grant() -> set[str]:
    granted: set[str] = set()
    files = [SQL / "init.sql", *sorted((SQL / "migrations").glob("*.sql"))]
    pattern = re.compile(r"GRANT\s+([A-Z,\s]+?)\s+ON\s+(?:TABLE\s+)?([a-z0-9_,\s]+?)\s+TO\s+sicna_app", re.I)
    for path in files:
        for privileges, tables in pattern.findall(path.read_text(encoding="utf-8")):
            if "TRUNCATE" in privileges.upper() or "ALL" in privileges.upper().split():
                granted.update(t.strip().lower() for t in tables.split(",") if t.strip())
    return granted


def test_el_codigo_trunca_tablas_conocidas():
    assert {"his_coverage_children", "his_coverage_packages", "his_coverage_services"} <= truncated_tables()


def test_cada_truncate_del_codigo_tiene_permiso_para_sicna_app():
    faltan = truncated_tables() - tables_with_truncate_grant()
    assert not faltan, f"Falta GRANT TRUNCATE ... TO sicna_app en una migracion para: {sorted(faltan)}"

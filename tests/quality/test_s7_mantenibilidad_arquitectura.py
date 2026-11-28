"""Escenario S7 - MANTENIBILIDAD: las capas del monolito modular respetan sus dependencias.

Fuente: equipo de desarrollo. Estimulo: cambiar la tecnologia de datos (p. ej. PostgreSQL o la BD de
HIS-MINSA) o el framework web. Respuesta: el cambio queda en repositorios/handlers; las reglas del
negocio (domain/ y services/) no se tocan.
Medida: 0 imports de framework o drivers en domain/; 0 en services/ salvo la deuda tecnica listada.

Se analiza el codigo fuente (AST), sin ejecutarlo; corre en CI con el resto de pytest.
"""

import ast
from pathlib import Path

import pytest

MODULES = Path(__file__).resolve().parents[2] / "src" / "modules"

FRAMEWORK_AND_DRIVERS = ("fastapi", "starlette", "pydantic", "asyncpg", "pymssql")
DATA_ACCESS = ("core.db.connection", "core.db.sqlserver")

# Deuda tecnica conocida: servicios que aun acceden a la BD sin pasar por un repositorio.
# Al corregirlos, quitarlos de aqui; agregar uno nuevo hace fallar la prueba.
# (his_territory_service.py estaba aqui; su SQL se movio a repositories/his_territory_repository.py.)
KNOWN_DEBT: set[str] = set()
# Importar solo la CLASE de error de HIS para degradar el servicio (no la conexion) es aceptable.
ALLOWED_NAMES = {"SqlServerUnavailableError"}


def imports_of(path: Path) -> list[tuple[str, list[str]]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, []) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            # Se conservan los puntos del import relativo ("...user.repositories"): indican de que modulo viene.
            found.append(("." * node.level + (node.module or ""), [alias.name for alias in node.names]))
    return found


def files(layer: str) -> list[Path]:
    return sorted(MODULES.glob(f"*/{layer}/*.py"))


def rel(path: Path) -> str:
    return path.relative_to(MODULES).as_posix()


def test_hay_modulos_con_capas():
    modules = [p for p in MODULES.iterdir() if p.is_dir() and not p.name.startswith("__")]
    assert len(modules) >= 20
    assert len(files("domain")) >= 20 and len(files("services")) >= 50


@pytest.mark.parametrize("path", files("domain"), ids=rel)
def test_dominio_no_depende_de_framework_ni_bd(path):
    for module, _ in imports_of(path):
        assert not module.startswith(FRAMEWORK_AND_DRIVERS), f"{rel(path)} importa {module}"
        assert not module.endswith(DATA_ACCESS), f"{rel(path)} accede a la BD ({module})"
        assert ".repositories" not in module and ".handlers" not in module, f"{rel(path)} depende de {module}"


@pytest.mark.parametrize("path", files("services"), ids=rel)
def test_servicios_no_dependen_de_framework_ni_drivers(path):
    for module, _ in imports_of(path):
        assert not module.startswith(FRAMEWORK_AND_DRIVERS), f"{rel(path)} importa {module}"
        assert ".handlers" not in module, f"{rel(path)} depende de la capa de presentacion ({module})"


@pytest.mark.parametrize("path", [p for p in files("services") if rel(p) not in KNOWN_DEBT], ids=rel)
def test_servicios_acceden_a_datos_solo_por_repositorios(path):
    for module, names in imports_of(path):
        if module.endswith(DATA_ACCESS):
            assert set(names) <= ALLOWED_NAMES, f"{rel(path)} usa {names} de {module}: deberia pasar por un repositorio"


# ADR-002: el handler (presentacion) llama al servicio, no al repositorio.
# Unica excepcion, a proposito: las estadisticas de HIS leen el modelo de lectura precalculado
# (tablas his_coverage_*) directamente: es el lado de consulta de CQRS, sin reglas de negocio.
CQRS_READ_HANDLERS = {"his/handlers/his_population_handlers.py"}


@pytest.mark.parametrize("path", [p for p in files("handlers") if rel(p) not in CQRS_READ_HANDLERS], ids=rel)
def test_handlers_no_usan_repositorios(path):
    for module, _ in imports_of(path):
        assert ".repositories" not in module, f"{rel(path)} usa {module}: debe pasar por un servicio"


def module_of(path: Path) -> str:
    return rel(path).split("/")[0]


# ADR-003: un modulo usa los SERVICIOS de otro modulo, nunca sus repositorios.
@pytest.mark.parametrize("path", files("services") + files("handlers"), ids=rel)
def test_modulos_no_usan_repositorios_de_otros_modulos(path):
    own = module_of(path)
    for module, _ in imports_of(path):
        if ".repositories" in module:
            parts = module.lstrip(".").split(".")
            other = parts[0] if module.startswith("...") else own
            assert other == own, f"{rel(path)} usa el repositorio de '{other}': debe usar su servicio"


def test_la_deuda_tecnica_listada_sigue_existiendo():
    """Si alguien corrige la deuda, esta prueba avisa para quitarla de KNOWN_DEBT."""
    for debt in KNOWN_DEBT:
        modules = [m for m, _ in imports_of(MODULES / debt)]
        assert any(m.endswith(DATA_ACCESS) for m in modules), f"{debt} ya no accede directo a la BD: quitalo de KNOWN_DEBT"

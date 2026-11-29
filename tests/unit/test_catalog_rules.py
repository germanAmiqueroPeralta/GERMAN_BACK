"""Reglas del catalogo SISNAT: rango de la prestacion dentro del paquete, grupo por defecto,
listado con inactivos y borrado fisico vs logico (con una conexion falsa, sin PostgreSQL).
"""

from uuid import uuid4

import pytest

import src.modules.care_package.repositories.care_package_delete_repository as package_delete_repo
import src.modules.care_package.repositories.care_package_get_all_repository as package_get_all_repo
import src.modules.care_service.repositories.care_service_delete_repository as service_delete_repo
from src.modules.care_package.domain.care_package_domain import CarePackage
from src.modules.care_package.seeders.care_package_seeder import CARE_PACKAGES
from src.modules.care_package.services.care_packages_service import carePackageService
from src.modules.care_service.domain.care_service_domain import DEFAULT_GROUP_NAME, CareService
from src.modules.care_service.domain.care_service_errors import CareServiceValidationError
from src.modules.care_service.handlers.care_service_create_handler import CareServiceCreateRequest
from src.modules.care_service.seeders.care_service_seeder import CARE_SERVICES
from src.modules.care_service.services.care_service_validate_service import validate_care_service


def make_package(**kw) -> CarePackage:
    base = dict(id=uuid4(), code="IAG_08", name="Neonatos", min_age_days=0, max_age_days=28)
    return CarePackage(**{**base, **kw})


def make_service(package: CarePackage, **kw) -> CareService:
    base = dict(id=uuid4(), package_id=package.id, code="CNV", name="CNV", min_age_days=0, max_age_days=28)
    return CareService(**{**base, **kw})


@pytest.fixture
def with_package(monkeypatch):
    def install(package: CarePackage) -> CarePackage:
        async def get_by_id(item_id):
            return package if item_id == package.id else None

        monkeypatch.setattr(carePackageService, "get_by_id", get_by_id)
        return package

    return install


# ---------- Rango de la prestacion dentro del paquete ----------

class TestServiceRangeWithinPackage:
    async def test_rango_igual_al_del_paquete_es_valido(self, with_package):
        package = with_package(make_package())
        await validate_care_service(make_service(package), check_package=True)

    @pytest.mark.parametrize("min_age, max_age", [(0, 29), (10, 60)])
    async def test_maximo_fuera_del_paquete(self, with_package, min_age, max_age):
        package = with_package(make_package())
        with pytest.raises(CareServiceValidationError, match="dentro del rango de su paquete"):
            await validate_care_service(make_service(package, min_age_days=min_age, max_age_days=max_age), check_package=True)

    async def test_minimo_fuera_del_paquete(self, with_package):
        package = with_package(make_package(min_age_days=365, max_age_days=729))
        with pytest.raises(CareServiceValidationError, match=r"\(300-400 dias\).*\(365-729 dias\)"):
            await validate_care_service(make_service(package, min_age_days=300, max_age_days=400), check_package=True)

    async def test_se_valida_al_editar_sin_cambiar_de_paquete(self, with_package):
        package = with_package(make_package())
        with pytest.raises(CareServiceValidationError, match="dentro del rango"):
            await validate_care_service(make_service(package, max_age_days=90), check_package=False)

    async def test_editar_en_paquete_inactivo_sin_moverla_se_permite(self, with_package):
        package = with_package(make_package(active=False))
        await validate_care_service(make_service(package), check_package=False)

    def test_el_catalogo_sembrado_cumple_la_regla(self):
        ranges = {code: (min_age, max_age) for code, _name, min_age, max_age, _desc, _risk in CARE_PACKAGES}
        for package_code, groups in CARE_SERVICES.items():
            low, high = ranges[package_code]
            for _group, services in groups:
                for code, _name, min_age, max_age in services:
                    assert low <= min_age <= max_age <= high, f"{package_code}/{code}"


# ---------- Grupo por defecto ----------

class TestDefaultGroup:
    def test_el_grupo_por_defecto_es_el_del_seeder(self):
        assert DEFAULT_GROUP_NAME == "DIRECTO"
        seeded = {group for groups in CARE_SERVICES.values() for group, _services in groups}
        assert DEFAULT_GROUP_NAME in seeded
        assert "DIRECT" not in seeded

    def test_dominio_y_esquema_usan_el_mismo_grupo(self):
        package = make_package()
        assert make_service(package).group_name == DEFAULT_GROUP_NAME
        body = CareServiceCreateRequest(package_id=package.id, code="X1", name="X", min_age_days=0, max_age_days=1)
        assert body.group_name == DEFAULT_GROUP_NAME


# ---------- Repositorios con conexion falsa ----------

class FakeConnection:
    def __init__(self, in_use=False, affected=1, rows=None):
        self.in_use = in_use
        self.affected = affected
        self.rows = rows or []
        self.executed: list[str] = []
        self.args: list[tuple] = []
        self.closed = False

    async def fetchval(self, _sql, *_args):
        return self.in_use

    async def execute(self, sql, *_args):
        self.executed.append(" ".join(sql.split()))
        verb = sql.split()[0].upper()
        return f"{verb} {self.affected}"

    async def fetch(self, sql, *args):
        self.executed.append(" ".join(sql.split()))
        self.args.append(args)
        return self.rows

    async def close(self):
        self.closed = True


def use_connection(monkeypatch, module, conn: FakeConnection):
    async def get_connection():
        return conn

    monkeypatch.setattr(module, "get_connection", get_connection)


class TestDeleteRepositories:
    @pytest.mark.parametrize("module, delete", [
        (package_delete_repo, package_delete_repo.delete_care_package),
        (service_delete_repo, service_delete_repo.delete_care_service),
    ])
    async def test_sin_uso_se_borra_fisicamente(self, monkeypatch, module, delete):
        conn = FakeConnection(in_use=False)
        use_connection(monkeypatch, module, conn)
        assert await delete(uuid4()) == "deleted"
        assert conn.executed[0].startswith("DELETE FROM")
        assert conn.closed

    @pytest.mark.parametrize("module, delete", [
        (package_delete_repo, package_delete_repo.delete_care_package),
        (service_delete_repo, service_delete_repo.delete_care_service),
    ])
    async def test_en_uso_solo_se_desactiva(self, monkeypatch, module, delete):
        conn = FakeConnection(in_use=True)
        use_connection(monkeypatch, module, conn)
        assert await delete(uuid4()) == "deactivated"
        assert conn.executed == [conn.executed[0]]
        assert conn.executed[0].startswith("UPDATE") and "active = false" in conn.executed[0]

    @pytest.mark.parametrize("in_use", [False, True])
    async def test_inexistente_devuelve_not_found(self, monkeypatch, in_use):
        conn = FakeConnection(in_use=in_use, affected=0)
        use_connection(monkeypatch, package_delete_repo, conn)
        assert await package_delete_repo.delete_care_package(uuid4()) == "not_found"


class TestListInactive:
    @pytest.mark.parametrize("include_inactive", [False, True])
    async def test_el_listado_pasa_el_filtro_como_parametro(self, monkeypatch, include_inactive):
        conn = FakeConnection()
        use_connection(monkeypatch, package_get_all_repo, conn)
        assert await package_get_all_repo.get_all_care_packages(include_inactive) == []
        assert "WHERE active = true OR $1::boolean" in conn.executed[0]
        assert conn.args[0] == (include_inactive,)

    async def test_por_defecto_solo_activos(self, monkeypatch):
        conn = FakeConnection()
        use_connection(monkeypatch, package_get_all_repo, conn)
        await package_get_all_repo.get_all_care_packages()
        assert conn.args[0] == (False,)

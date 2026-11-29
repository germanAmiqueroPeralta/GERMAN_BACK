"""Pruebas HTTP del catalogo SISNAT (`/api/care-packages`, `/api/care-services`).

Sin PostgreSQL: la sesion, los permisos y los repositorios se reemplazan por dobles de prueba.
Los permisos de cada rol salen del seeder real (`permission_seeder.ROLE_PERMISSIONS`), asi la
prueba falla si alguien le da escritura del catalogo a `health_staff` o a `guardian`.
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from asyncpg.exceptions import UniqueViolationError
from fastapi.testclient import TestClient

import src.core.security.auth_middleware as auth_middleware
from main import app
from src.core.security.cookies import ACCESS_TOKEN_COOKIE
from src.core.security.jwt import create_access_token
from src.modules.care_package.domain.care_package_domain import CarePackage
from src.modules.care_package.repositories.care_package_repositories import carePackageRepository
from src.modules.care_service.domain.care_service_domain import CareService
from src.modules.care_service.repositories.care_service_repositories import careServiceRepository
from src.modules.permission.domain.permission_catalog import PERMISSIONS
from src.modules.permission.seeders.permission_seeder import FULL_ACCESS_ROLES, ROLE_PERMISSIONS
from src.modules.permission.services.permissions_service import permissionService
from src.modules.session.repositories.session_repositories import sessionRepository

ROLES = ["admin", "health_staff", "guardian"]


def role_has(role: str, code: str) -> bool:
    return role in FULL_ACCESS_ROLES or code in ROLE_PERMISSIONS.get(role, [])


@pytest.fixture
def login(monkeypatch):
    """Devuelve una funcion que crea un TestClient autenticado con el rol indicado."""
    users: dict[str, str] = {}

    async def access(_token_hash):
        user_id = current["user_id"]
        return {
            "id": uuid4(),
            "user_id": UUID(user_id),
            "device_id": uuid4(),
            "last_activity_at": datetime.now(timezone.utc),
            "must_change_password": False,
            "role_name": users[user_id],
            "mfa_enabled": True,
        }

    async def user_has(user_id, code):
        return role_has(users[str(user_id)], code)

    async def no_event(*_args, **_kwargs):
        return None

    current: dict[str, str] = {}
    monkeypatch.setattr(sessionRepository, "access", access)
    monkeypatch.setattr(permissionService, "user_has", user_has)
    monkeypatch.setattr(auth_middleware, "log_auth_event", no_event)

    def make(role: str) -> TestClient:
        user_id = str(uuid4())
        users[user_id] = role
        current["user_id"] = user_id
        token = create_access_token({"sub": user_id, "sid": str(uuid4())})
        return TestClient(app, cookies={ACCESS_TOKEN_COOKIE: token})

    return make


def package(**kw) -> CarePackage:
    base = dict(id=uuid4(), code="IAG_08", name="Neonatos", min_age_days=0, max_age_days=28)
    return CarePackage(**{**base, **kw})


def service(**kw) -> CareService:
    base = dict(id=uuid4(), package_id=uuid4(), code="CNV", name="Cumple CNV", min_age_days=0, max_age_days=28)
    return CareService(**{**base, **kw})


PACKAGE_BODY = {"code": "IAG_30", "name": "Seis anos", "min_age_days": 2190, "max_age_days": 2554}


def service_body(package_id) -> dict:
    return {"package_id": str(package_id), "code": "CRED_6", "name": "CRED 6", "min_age_days": 0, "max_age_days": 28}


# ---------- Permisos (403) ----------

WRITE_ENDPOINTS = [
    ("POST", "/api/care-packages", "care_package.post"),
    ("PUT", "/api/care-packages/{id}", "care_package.put"),
    ("DELETE", "/api/care-packages/{id}", "care_package.delete"),
    ("POST", "/api/care-services", "care_service.post"),
    ("PUT", "/api/care-services/{id}", "care_service.put"),
    ("DELETE", "/api/care-services/{id}", "care_service.delete"),
]


@pytest.mark.parametrize("role", ["health_staff", "guardian"])
@pytest.mark.parametrize("method, path, code", WRITE_ENDPOINTS)
def test_escrituras_del_catalogo_rechazadas_sin_permiso(login, role, method, path, code):
    body = PACKAGE_BODY if "packages" in path else service_body(uuid4())
    response = login(role).request(method, path.format(id=uuid4()), json=body if method != "DELETE" else None)
    assert response.status_code == 403
    assert code in response.json()["msg"]


@pytest.mark.parametrize("path", ["/api/care-packages", "/api/care-services"])
def test_guardian_no_lee_el_catalogo(login, path):
    assert login("guardian").get(path).status_code == 403


def test_health_staff_lee_el_catalogo_en_solo_lectura(login, monkeypatch):
    seen = {}

    async def get_all_packages(include_inactive=False):
        seen["include_inactive"] = include_inactive
        return [package()]

    async def get_all_services(_package_id):
        return [service()]

    monkeypatch.setattr(carePackageRepository, "get_all", get_all_packages)
    monkeypatch.setattr(careServiceRepository, "get_all", get_all_services)
    client = login("health_staff")

    packages = client.get("/api/care-packages")
    assert packages.status_code == 200
    assert packages.json()["meta"]["count"] == 1
    assert seen["include_inactive"] is False
    assert client.get("/api/care-services").status_code == 200


def test_el_catalogo_cubre_los_permisos_declarados():
    for code in ("care_package.get", "care_package.put", "care_service.get"):
        assert code in PERMISSIONS
    assert not role_has("health_staff", "care_package.put")


# ---------- Listado con inactivos (reactivacion) ----------

def test_include_inactive_exige_permiso_de_edicion(login, monkeypatch):
    async def get_all_packages(include_inactive=False):
        raise AssertionError("no deberia consultar la BD")

    monkeypatch.setattr(carePackageRepository, "get_all", get_all_packages)
    response = login("health_staff").get("/api/care-packages?include_inactive=true")
    assert response.status_code == 403
    assert "care_package.put" in response.json()["msg"]


def test_admin_lista_paquetes_inactivos(login, monkeypatch):
    async def get_all_packages(include_inactive=False):
        items = [package()]
        return items + [package(code="IAG_99", active=False)] if include_inactive else items

    monkeypatch.setattr(carePackageRepository, "get_all", get_all_packages)
    client = login("admin")

    response = client.get("/api/care-packages?include_inactive=true")
    assert response.status_code == 200
    assert [p["active"] for p in response.json()["data"]] == [True, False]
    assert client.get("/api/care-packages").json()["meta"]["count"] == 1


def test_admin_reactiva_un_paquete(login, monkeypatch):
    inactive = package(active=False)
    saved = {}

    async def get_by_id(_id):
        return inactive

    async def update(care_package):
        saved["pkg"] = care_package
        return care_package

    monkeypatch.setattr(carePackageRepository, "get_by_id", get_by_id)
    monkeypatch.setattr(carePackageRepository, "update", update)

    response = login("admin").put(f"/api/care-packages/{inactive.id}", json={"active": True})
    assert response.status_code == 200
    assert response.json()["data"]["active"] is True
    assert saved["pkg"].code == inactive.code  # el resto de campos se conserva


# ---------- Conflictos (409) ----------

def test_codigo_de_paquete_duplicado_devuelve_409(login, monkeypatch):
    async def create(_care_package):
        raise UniqueViolationError("duplicate key value violates unique constraint")

    monkeypatch.setattr(carePackageRepository, "create", create)
    response = login("admin").post("/api/care-packages", json=PACKAGE_BODY)
    assert response.status_code == 409
    assert response.json()["msg"] == "Ya existe un paquete de atencion con ese codigo"


def test_codigo_de_paquete_duplicado_al_editar_devuelve_409(login, monkeypatch):
    current = package()

    async def get_by_id(_id):
        return current

    async def update(_care_package):
        raise UniqueViolationError("duplicate key value violates unique constraint")

    monkeypatch.setattr(carePackageRepository, "get_by_id", get_by_id)
    monkeypatch.setattr(carePackageRepository, "update", update)
    response = login("admin").put(f"/api/care-packages/{current.id}", json={"code": "IAG_09"})
    assert response.status_code == 409


def test_codigo_de_prestacion_duplicado_en_el_paquete_devuelve_409(login, monkeypatch):
    pkg = package()

    async def get_package(_id):
        return pkg

    async def create(_care_service):
        raise UniqueViolationError("duplicate key value violates unique constraint")

    monkeypatch.setattr(carePackageRepository, "get_by_id", get_package)
    monkeypatch.setattr(careServiceRepository, "create", create)
    response = login("admin").post("/api/care-services", json=service_body(pkg.id))
    assert response.status_code == 409
    assert response.json()["msg"] == "Ya existe una prestacion con ese codigo en el paquete"


# ---------- Validaciones ----------

def test_codigo_de_paquete_largo_valido_segun_backend(login, monkeypatch):
    async def create(care_package):
        return care_package

    monkeypatch.setattr(carePackageRepository, "create", create)
    response = login("admin").post("/api/care-packages", json={**PACKAGE_BODY, "code": "A" * 50})
    assert response.status_code == 201
    assert login("admin").post("/api/care-packages", json={**PACKAGE_BODY, "code": "A" * 51}).status_code == 422


def test_prestacion_fuera_del_rango_del_paquete_devuelve_400(login, monkeypatch):
    pkg = package(min_age_days=0, max_age_days=28)

    async def get_package(_id):
        return pkg

    async def create(_care_service):
        raise AssertionError("no deberia insertar")

    monkeypatch.setattr(carePackageRepository, "get_by_id", get_package)
    monkeypatch.setattr(careServiceRepository, "create", create)
    body = {**service_body(pkg.id), "max_age_days": 60}
    response = login("admin").post("/api/care-services", json=body)
    assert response.status_code == 400
    assert "dentro del rango de su paquete" in response.json()["msg"]


def test_prestacion_sin_grupo_usa_directo(login, monkeypatch):
    pkg = package()

    async def get_package(_id):
        return pkg

    async def create(care_service):
        return care_service

    monkeypatch.setattr(carePackageRepository, "get_by_id", get_package)
    monkeypatch.setattr(careServiceRepository, "create", create)
    response = login("admin").post("/api/care-services", json=service_body(pkg.id))
    assert response.status_code == 201
    assert response.json()["data"]["group_name"] == "DIRECTO"


# ---------- Borrado fisico vs logico (mensajes HTTP) ----------

@pytest.mark.parametrize(
    "path, repository, result, message",
    [
        ("/api/care-packages/{id}", carePackageRepository, "deleted", "Paquete de atencion eliminado correctamente"),
        (
            "/api/care-packages/{id}",
            carePackageRepository,
            "deactivated",
            "Paquete de atencion desactivado porque tiene prestaciones",
        ),
        ("/api/care-services/{id}", careServiceRepository, "deleted", "Prestacion eliminada correctamente"),
        (
            "/api/care-services/{id}",
            careServiceRepository,
            "deactivated",
            "Prestacion desactivada porque tiene controles o reclamos registrados",
        ),
    ],
)
def test_borrado_responde_segun_uso(login, monkeypatch, path, repository, result, message):
    async def delete(_id):
        return result

    monkeypatch.setattr(repository, "delete", delete)
    response = login("admin").delete(path.format(id=uuid4()))
    assert response.status_code == 200
    assert response.json()["msg"] == message


@pytest.mark.parametrize("path, repository", [("/api/care-packages/{id}", carePackageRepository), ("/api/care-services/{id}", careServiceRepository)])
def test_borrado_de_inexistente_devuelve_404(login, monkeypatch, path, repository):
    async def delete(_id):
        return "not_found"

    monkeypatch.setattr(repository, "delete", delete)
    assert login("admin").delete(path.format(id=uuid4())).status_code == 404

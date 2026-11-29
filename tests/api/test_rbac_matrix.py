"""Matriz RBAC automatica: 401/403 por endpoint y por rol (Constitucion, Principio IV; hallazgo CN5).

Recorre TODAS las rutas de la app (`main.app`) y lee el permiso que exige cada una de su
dependencia `require_permission("<code>")` (el codigo vive en el closure de la dependencia, ver
`src/core/security/permission_guard.py`). La matriz rol -> permiso sale del seeder real
(`permission_seeder.FULL_ACCESS_ROLES` / `ROLE_PERMISSIONS`), asi que un endpoint nuevo o un
permiso nuevo quedan cubiertos sin tocar este archivo.

Sin PostgreSQL ni SQL Server: la sesion y `permissionService.user_has` se simulan como en
`test_catalog_api.py`. Los accesos a datos (pool de PostgreSQL, SQL Server y el alcance
territorial) se reemplazan por espias: en un 403 ninguno debe ejecutarse, lo que demuestra que
el handler no se alcanzo.

Orden de validacion: FastAPI resuelve las dependencias (y `require_permission` es siempre la
primera de cada ruta) ANTES de validar path/query/body, asi que el 403 se comprueba sin cuerpo:
ninguna ruta necesita un cuerpo valido para recibir su 403 (si alguna lo necesitara, esta prueba
fallaria con 422 en vez de 403).
"""

import inspect
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import routing
from fastapi.testclient import TestClient

import src.core.db.connection as pg_connection
import src.core.db.sqlserver as sqlserver
import src.core.security.auth_middleware as auth_middleware
import src.core.security.permission_guard as permission_guard
from main import app
from src.core.config.config import config
from src.core.security.cookies import ACCESS_TOKEN_COOKIE
from src.core.security.jwt import create_access_token
from src.core.security.territorial_scope import TerritorialScope
from src.modules.permission.domain.permission_catalog import PERMISSIONS
from src.modules.permission.seeders.permission_seeder import FULL_ACCESS_ROLES, ROLE_PERMISSIONS
from src.modules.permission.services.permissions_service import permissionService
from src.modules.session.repositories.session_repositories import sessionRepository
from src.modules.user_region.services.user_regions_service import userRegionService

ROLES = ["admin", "health_staff", "guardian"]

# Rutas publicas (sin require_permission). Lista explicita: debe coincidir con
# `AuthMiddleware.PUBLIC_PATHS` y con el contrato de specs/006 (`/auth/login`, `/auth/login/mfa`,
# `/auth/logout`, `/auth/register` publicos) mas la raiz de salud `/api`.
PUBLIC_ROUTES = {
    ("GET", "/api"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/login/mfa"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/register"),
}

PERMISSION_DENIED = "No tienes permiso para esta accion"


# ---------- Descubrimiento de rutas y permisos ----------

@dataclass(frozen=True)
class Route:
    method: str
    path: str
    codes: tuple[str, ...]

    @property
    def id(self) -> str:
        return f"{self.method} {self.path}"


def _is_permission_guard(call) -> bool:
    return (
        call is not None
        and getattr(call, "__module__", None) == permission_guard.__name__
        and getattr(call, "__qualname__", "").startswith("require_permission.")
    )


def _required_codes(dependant) -> list[str]:
    codes: list[str] = []
    for dep in dependant.dependencies:
        if _is_permission_guard(dep.call):
            codes.append(inspect.getclosurevars(dep.call).nonlocals["code"])
        codes.extend(_required_codes(dep))
    return codes


def _api_routes():
    """Rutas efectivas de la app (incluye prefijos y dependencias de los routers incluidos)."""
    iter_with_context = getattr(routing, "_iter_routes_with_context", None)
    if iter_with_context is None:  # FastAPI sin routers perezosos: las rutas ya estan aplanadas
        for route in app.routes:
            if isinstance(route, routing.APIRoute):
                yield route
        return
    for original, context in iter_with_context(app.routes):
        route = context or original
        if getattr(route, "dependant", None) is not None:
            yield route


def discover_routes() -> list[Route]:
    found = []
    for route in _api_routes():
        codes = tuple(_required_codes(route.dependant))
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            found.append(Route(method, route.path, codes))
    return found


ALL_ROUTES = discover_routes()
PROTECTED_ROUTES = [r for r in ALL_ROUTES if (r.method, r.path) not in PUBLIC_ROUTES]


def role_has(role: str, code: str) -> bool:
    return role in FULL_ACCESS_ROLES or code in ROLE_PERMISSIONS.get(role, [])


def missing_codes(role: str, route: Route) -> list[str]:
    return [code for code in route.codes if not role_has(role, code)]


DENIED_CASES = [
    pytest.param(route, role, id=f"{role}:{route.id}")
    for route in PROTECTED_ROUTES
    for role in ROLES
    if missing_codes(role, route)
]
ALLOWED_CASES = [
    pytest.param(route, role, id=f"{role}:{route.id}")
    for route in PROTECTED_ROUTES
    for role in ROLES
    if route.codes and not missing_codes(role, route)
]
PROTECTED_PARAMS = [pytest.param(route, id=route.id) for route in PROTECTED_ROUTES]


def concrete_path(path: str) -> str:
    """Parametros de ruta minimos: UUID aleatorio, salvo el DNI de HIS."""

    def value(match: re.Match) -> str:
        name = match.group(1).split(":")[0]
        return "12345678" if name == "document_number" else str(uuid4())

    return re.sub(r"\{([^}]+)\}", value, path)


# ---------- Doble de sesion y espias ----------

class HandlerReached(Exception):
    """Lo lanzan los espias de acceso a datos: la peticion llego mas alla de los guards."""


@pytest.fixture
def rbac(monkeypatch):
    state = {"users": {}, "checked": [], "data_access": [], "scope_calls": 0, "denied_events": []}

    async def access(_token_hash):
        user_id = state["current"]
        return {
            "id": uuid4(),
            "user_id": UUID(user_id),
            "device_id": uuid4(),
            "last_activity_at": datetime.now(timezone.utc),
            "must_change_password": False,
            "role_name": state["users"][user_id],
            "mfa_enabled": True,
        }

    async def user_has(user_id, code):
        state["checked"].append(code)
        return role_has(state["users"][str(user_id)], code)

    async def log_auth_event(action, *_args, **_kwargs):
        if action == "ACCESS_DENIED":
            state["denied_events"].append(_args)

    async def scope_of(_user_id):
        state["scope_calls"] += 1
        return TerritorialScope.everything()

    async def pg_pool():
        state["data_access"].append("postgresql")
        raise HandlerReached("PostgreSQL")

    def mssql(*_args, **_kwargs):
        state["data_access"].append("sqlserver")
        raise HandlerReached("SQL Server")

    monkeypatch.setattr(sessionRepository, "access", access)
    monkeypatch.setattr(permissionService, "user_has", user_has)
    monkeypatch.setattr(auth_middleware, "log_auth_event", log_auth_event)
    monkeypatch.setattr(userRegionService, "scope_of", scope_of)
    monkeypatch.setattr(pg_connection, "_get_pool", pg_pool)
    monkeypatch.setattr(sqlserver, "_fetch", mssql)
    monkeypatch.setattr(sqlserver, "_connect", mssql)

    def client_for(role: str) -> TestClient:
        user_id = str(uuid4())
        state["users"][user_id] = role
        state["current"] = user_id
        token = create_access_token({"sub": user_id, "sid": str(uuid4())})
        return TestClient(app, cookies={ACCESS_TOKEN_COOKIE: token}, raise_server_exceptions=False)

    state["client_for"] = client_for
    return state


# ---------- Inventario ----------

def test_se_descubren_las_rutas_de_todos_los_modulos():
    assert len(PROTECTED_ROUTES) > 100
    prefixes = {r.path.split("/")[2] for r in PROTECTED_ROUTES}
    for module in ("auth", "users", "roles", "children", "claims", "portal", "his", "audit-logs"):
        assert module in prefixes


def test_toda_ruta_no_publica_exige_un_permiso():
    without_guard = [r.id for r in PROTECTED_ROUTES if not r.codes]
    assert without_guard == [], f"Rutas sin require_permission: {without_guard}"


def test_las_rutas_publicas_no_exigen_permiso_y_existen():
    routes = {(r.method, r.path): r for r in ALL_ROUTES}
    for key in PUBLIC_ROUTES:
        assert key in routes, f"Ruta publica inexistente: {key}"
        assert routes[key].codes == (), f"Ruta publica con permiso: {key}"


def test_lista_publica_coincide_con_el_middleware():
    api_public = {p for p in auth_middleware.PUBLIC_PATHS if p.startswith("/api")}
    assert api_public == {path for _method, path in PUBLIC_ROUTES}


def test_los_permisos_de_las_rutas_existen_en_el_catalogo_y_en_el_seeder():
    for route in PROTECTED_ROUTES:
        for code in route.codes:
            assert code in PERMISSIONS, f"{route.id}: {code} no esta en el catalogo"
    for role, codes in ROLE_PERMISSIONS.items():
        assert set(codes) <= set(PERMISSIONS), f"{role} tiene permisos fuera del catalogo"


def test_la_matriz_genera_casos_para_cada_rol():
    denied_roles = {p.values[1] for p in DENIED_CASES}
    assert denied_roles == {"health_staff", "guardian"}  # admin tiene todo el catalogo
    assert {p.values[1] for p in ALLOWED_CASES} == set(ROLES)


# ---------- 401: sin sesion ----------

anonymous = TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("route", PROTECTED_PARAMS)
def test_sin_sesion_devuelve_401(route):
    response = anonymous.request(route.method, concrete_path(route.path))
    assert response.status_code == 401


@pytest.mark.parametrize("route", PROTECTED_PARAMS)
def test_sesion_revocada_devuelve_401(rbac, monkeypatch, route):
    client = rbac["client_for"]("admin")

    async def revoked(_token_hash):
        return None

    monkeypatch.setattr(sessionRepository, "access", revoked)
    response = client.request(route.method, concrete_path(route.path))
    assert response.status_code == 401
    assert rbac["data_access"] == [] and rbac["checked"] == []


# ---------- 403: rol sin permiso ----------

@pytest.mark.parametrize("route, role", DENIED_CASES)
def test_rol_sin_permiso_recibe_403_sin_llegar_al_handler(rbac, route, role):
    response = rbac["client_for"](role).request(route.method, concrete_path(route.path))

    assert response.status_code == 403, response.text
    msg = response.json()["msg"]
    assert PERMISSION_DENIED in msg
    assert any(code in msg for code in missing_codes(role, route))
    assert rbac["data_access"] == [], "el handler llego a la base de datos"
    assert rbac["scope_calls"] == 0, "se calculo el alcance territorial antes del permiso"
    assert len(rbac["denied_events"]) == 1, "falta el evento ACCESS_DENIED"


# ---------- Rol con permiso: el guard deja pasar ----------

@pytest.mark.parametrize("route, role", ALLOWED_CASES)
def test_rol_con_permiso_no_recibe_403(rbac, monkeypatch, route, role):
    # Sin esto, /portal/children responde un 403 de negocio (PUBLIC_REGISTRATION apagado).
    monkeypatch.setattr(config, "public_registration", True)

    response = rbac["client_for"](role).request(route.method, concrete_path(route.path))

    assert response.status_code not in (401, 403), response.text
    assert set(route.codes) <= set(rbac["checked"])
    assert rbac["denied_events"] == []

"""Pruebas HTTP de la revision de reclamos (`PUT /api/claims/{id}`, spec 005 FR-011/FR-012).

Sin PostgreSQL: la sesion, los permisos, el alcance territorial y los repositorios se reemplazan
por dobles de prueba (mismo estilo que `test_catalog_api.py`).
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from asyncpg.exceptions import CheckViolationError
from fastapi.testclient import TestClient

import src.core.security.auth_middleware as auth_middleware
from main import app
from src.core.security.cookies import ACCESS_TOKEN_COOKIE
from src.core.security.jwt import create_access_token
from src.core.security.territorial_scope import TerritorialScope
from src.modules.claim.domain.claim_domain import Claim
from src.modules.claim.repositories.claim_repositories import claimRepository
from src.modules.permission.seeders.permission_seeder import FULL_ACCESS_ROLES, ROLE_PERMISSIONS
from src.modules.permission.services.permissions_service import permissionService
from src.modules.session.repositories.session_repositories import sessionRepository
from src.modules.user_region.services.user_regions_service import userRegionService


def role_has(role: str, code: str) -> bool:
    return role in FULL_ACCESS_ROLES or code in ROLE_PERMISSIONS.get(role, [])


@pytest.fixture
def login(monkeypatch):
    users: dict[str, str] = {}
    current: dict[str, str] = {}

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

    async def scope_of(_user_id):
        return TerritorialScope.everything()

    monkeypatch.setattr(sessionRepository, "access", access)
    monkeypatch.setattr(permissionService, "user_has", user_has)
    monkeypatch.setattr(auth_middleware, "log_auth_event", no_event)
    monkeypatch.setattr(userRegionService, "scope_of", scope_of)

    def make(role: str) -> TestClient:
        user_id = str(uuid4())
        users[user_id] = role
        current["user_id"] = user_id
        token = create_access_token({"sub": user_id, "sid": str(uuid4())})
        return TestClient(app, cookies={ACCESS_TOKEN_COOKIE: token})

    return make


@pytest.fixture
def stored(monkeypatch):
    """Un reclamo en memoria; `saved` guarda lo que el handler mando a actualizar."""
    state: dict = {"claim": None, "saved": None}

    async def get_by_id(_claim_id):
        return state["claim"]

    async def update(claim):
        state["saved"] = claim
        return claim

    monkeypatch.setattr(claimRepository, "get_by_id", get_by_id)
    monkeypatch.setattr(claimRepository, "update", update)

    def put(**kw) -> Claim:
        base = dict(
            id=uuid4(), child_id=uuid4(), requester_user_id=uuid4(), requester_dni="45678912",
            child_identifier="P-001", message="No registraron la vacuna",
        )
        state["claim"] = Claim(**{**base, **kw})
        return state["claim"]

    state["put"] = put
    return state


@pytest.mark.parametrize(
    "current, body",
    [
        ("pending", {"status": "in_review"}),
        ("pending", {"status": "resolved", "response": "Corregido"}),
        ("pending", {"status": "rejected", "response": "No procede"}),
        ("in_review", {"status": "resolved", "response": "Corregido"}),
        ("in_review", {"status": "rejected", "response": "No procede"}),
        ("in_review", {"response": "Seguimos verificando"}),
    ],
)
def test_coordinador_revisa_con_transicion_valida(login, stored, current, body):
    claim = stored["put"](status=current)
    response = login("health_staff").put(f"/api/claims/{claim.id}", json=body)
    assert response.status_code == 200, response.json()
    data = response.json()["data"]
    assert data["status"] == body.get("status", current)
    assert data["reviewed_by"] is not None


@pytest.mark.parametrize(
    "current, target",
    [
        ("resolved", "pending"),
        ("resolved", "in_review"),
        ("resolved", "rejected"),
        ("rejected", "pending"),
        ("rejected", "in_review"),
        ("rejected", "resolved"),
        ("in_review", "pending"),
    ],
)
@pytest.mark.parametrize("role", ["health_staff", "admin"])
def test_transicion_invalida_devuelve_400_sin_guardar(login, stored, role, current, target):
    claim = stored["put"](status=current, response="Respuesta previa")
    response = login(role).put(f"/api/claims/{claim.id}", json={"status": target, "response": "Respuesta previa"})
    assert response.status_code == 400
    assert "no se puede" in response.json()["msg"].lower()
    assert stored["saved"] is None


def test_reabrir_un_resuelto_explica_que_es_final(login, stored):
    claim = stored["put"](status="resolved", response="Listo")
    response = login("health_staff").put(f"/api/claims/{claim.id}", json={"status": "pending"})
    assert response.status_code == 400
    assert response.json()["msg"] == "El reclamo ya esta resuelto y no se puede reabrir ni cambiar de estado"


def test_resolver_sin_respuesta_sigue_dando_400(login, stored):
    claim = stored["put"](status="in_review")
    response = login("health_staff").put(f"/api/claims/{claim.id}", json={"status": "resolved"})
    assert response.status_code == 400
    assert response.json()["msg"] == "Para resolver o rechazar un reclamo debe enviar response"


@pytest.mark.parametrize("role", ["health_staff", "admin"])
def test_el_personal_no_edita_el_mensaje_del_padre(login, stored, role):
    claim = stored["put"](status="pending")
    response = login(role).put(f"/api/claims/{claim.id}", json={"message": "Otro texto", "status": "in_review"})
    assert response.status_code == 400
    assert response.json()["msg"] == "El mensaje del reclamo es del padre y no se puede modificar"
    assert stored["saved"] is None


def test_enviar_el_mismo_mensaje_no_lo_cambia(login, stored):
    claim = stored["put"](status="pending")
    response = login("health_staff").put(f"/api/claims/{claim.id}", json={"message": claim.message, "status": "in_review"})
    assert response.status_code == 200
    assert stored["saved"].message == claim.message


def test_guarda_de_la_bd_se_traduce_a_400(login, stored, monkeypatch):
    """Si otra revision cerro el reclamo entre la lectura y el UPDATE, el trigger 015 lo rechaza."""
    claim = stored["put"](status="pending")

    async def update(_claim):
        err = CheckViolationError("Claim status transition resolved -> in_review is not allowed")
        err.constraint_name = "claims_status_transition"
        raise err

    monkeypatch.setattr(claimRepository, "update", update)
    response = login("health_staff").put(f"/api/claims/{claim.id}", json={"status": "in_review"})
    assert response.status_code == 400
    assert response.json()["msg"] == "Cambio de estado del reclamo no permitido"


def test_guardian_no_revisa_reclamos(login, stored):
    claim = stored["put"](status="pending")
    response = login("guardian").put(f"/api/claims/{claim.id}", json={"status": "in_review"})
    assert response.status_code == 403
    assert "claim.put" in response.json()["msg"]
    assert stored["saved"] is None


def test_reclamo_inexistente_devuelve_404(login, stored):
    response = login("health_staff").put(f"/api/claims/{uuid4()}", json={"status": "in_review"})
    assert response.status_code == 404

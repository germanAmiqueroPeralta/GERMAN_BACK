"""Pruebas de la API REST a traves de HTTP (FastAPI TestClient).

No se usa `with TestClient(app)`, asi no corre el lifespan (que conecta a PostgreSQL): se
prueban las rutas publicas, la proteccion de autenticacion y la documentacion OpenAPI.
"""

import pytest
from fastapi.testclient import TestClient

from main import app
from src.core.security.cookies import ACCESS_TOKEN_COOKIE

client = TestClient(app)

PROTECTED_ENDPOINTS = [
    ("GET", "/api/children"),
    ("GET", "/api/care-packages"),
    ("GET", "/api/audit-logs"),
    ("GET", "/api/auth/me"),
]


def test_raiz_responde():
    response = client.get("/api")
    assert response.status_code == 200
    assert response.json()["message"] == "servidor corriendo correctamente"


def test_cabeceras_de_seguridad():
    headers = client.get("/api").headers
    assert headers.get("x-content-type-options") == "nosniff"


@pytest.mark.parametrize("method, path", PROTECTED_ENDPOINTS)
def test_endpoints_protegidos_sin_sesion_devuelven_401(method, path):
    response = client.request(method, path)
    assert response.status_code == 401


def test_token_invalido_devuelve_401():
    forged = TestClient(app, cookies={ACCESS_TOKEN_COOKIE: "token-falso"})
    assert forged.get("/api/children").status_code == 401


def test_openapi_documenta_los_endpoints():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert len(paths) > 20
    assert "/api/auth/login" in paths


def test_swagger_ui_disponible_en_desarrollo():
    response = client.get("/docs")
    assert response.status_code == 200
    assert "swagger" in response.text.lower()

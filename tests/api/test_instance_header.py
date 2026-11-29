"""Cabecera X-Instance (spec 008-despliegue-aws): identifica la replica del backend que respondio.

Se usa para demostrar el balanceo de carga del ALB: con dos replicas, peticiones seguidas a /api
alternan el valor. Debe estar en toda respuesta (tambien en errores) y no debe filtrar nada mas.
"""

import socket

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from main import app
from src.core.config import config as config_module
from src.core.config.config import Config, config
from src.core.http.exception_handlers import register_exception_handlers
from src.core.http.instance_header import INSTANCE_HEADER, InstanceHeaderMiddleware
from src.core.security.cookies import ACCESS_TOKEN_COOKIE

client = TestClient(app)


def test_instance_id_sale_de_la_variable_de_entorno():
    assert config.instance_id == "backend-pruebas"


def test_cabecera_en_respuesta_correcta():
    response = client.get("/api")
    assert response.status_code == 200
    assert response.headers[INSTANCE_HEADER] == "backend-pruebas"


@pytest.mark.parametrize(
    "method, path, status",
    [
        ("GET", "/api/children", 401),  # la corta AuthMiddleware antes de llegar a la ruta
        ("POST", "/api/auth/login", 422),  # cuerpo invalido
    ],
)
def test_cabecera_en_respuestas_de_error(method, path, status):
    response = client.request(method, path)
    assert response.status_code == status
    assert response.headers[INSTANCE_HEADER] == "backend-pruebas"


def test_cabecera_con_token_invalido():
    forged = TestClient(app, cookies={ACCESS_TOKEN_COOKIE: "token-falso"})
    response = forged.get("/api/children")
    assert response.status_code == 401
    assert response.headers[INSTANCE_HEADER] == "backend-pruebas"


def test_cabecera_en_404_y_docs():
    assert client.get("/no-existe").headers[INSTANCE_HEADER] == "backend-pruebas"
    assert client.get("/docs").headers[INSTANCE_HEADER] == "backend-pruebas"


def test_no_rompe_las_cabeceras_de_seguridad_ni_se_duplica():
    response = client.get("/api")
    assert response.headers.get_list(INSTANCE_HEADER) == ["backend-pruebas"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in response.headers["content-security-policy"]


def test_cabecera_en_500_de_excepcion_no_controlada():
    demo = FastAPI()
    register_exception_handlers(demo)
    demo.add_middleware(InstanceHeaderMiddleware)

    @demo.get("/falla")
    def falla():
        raise RuntimeError("detalle interno que no debe salir")

    response = TestClient(demo, raise_server_exceptions=False).get("/falla")
    assert response.status_code == 500
    assert response.headers[INSTANCE_HEADER] == "backend-pruebas"
    assert "detalle interno" not in response.text


def test_sin_instance_id_usa_el_hostname_saneado(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "mi host/01")
    assert config_module._hostname_id() == "mi-host-01"
    monkeypatch.setattr(socket, "gethostname", lambda: "")
    assert config_module._hostname_id() == "sicna"


@pytest.mark.parametrize("value", ["10.0.1.5:8000", "10.0.1.5", "a b", "x" * 65, "<script>"])
def test_instance_id_invalido_se_rechaza_al_arrancar(monkeypatch, value):
    monkeypatch.setattr(Config, "instance_id", value)
    assert any("INSTANCE_ID" in problem for problem in Config().problems())


def test_instance_id_valido_no_genera_problemas(monkeypatch):
    monkeypatch.setattr(Config, "instance_id", "backend-1")
    assert not any("INSTANCE_ID" in problem for problem in Config().problems())

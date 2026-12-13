"""Paginacion opcional de GET /children y GET /child-controls (compatible hacia atras)."""

import json
from datetime import date, timedelta
from uuid import uuid4

from src.core.security.territorial_scope import TerritorialScope
from src.modules.child.domain.child_domain import Child
from src.modules.child.handlers.child_get_all_handler import get_all_children_handler
from src.modules.child.repositories.child_repositories import childRepository
from src.modules.child.services.children_service import childService
from src.modules.child_control.handlers.child_control_get_all_handler import get_all_child_controls_handler
from src.modules.child_control.repositories.child_control_repositories import childControlRepository
from src.modules.child_control.services.child_controls_service import childControlService

FACILITY = uuid4()
SCOPE = TerritorialScope(unrestricted=False, facility_ids=frozenset({FACILITY}))
EMPTY = TerritorialScope(unrestricted=False, facility_ids=frozenset())


def body(response) -> dict:
    return json.loads(response.body)


def make_child() -> Child:
    return Child(
        id=uuid4(), padron_code="P-1", first_names="Ana", last_names="Rojas",
        birth_date=date.today() - timedelta(days=30), health_facility_id=FACILITY,
    )


async def aforbid(*_args, **_kwargs):
    raise AssertionError("no debia consultar")


async def test_sin_parametros_devuelve_la_lista_completa(monkeypatch):
    async def get_all(facility_ids=None):
        return [make_child()]

    monkeypatch.setattr(childRepository, "get_all", get_all)
    monkeypatch.setattr(childRepository, "get_page", aforbid)
    response = await get_all_children_handler(None)
    assert body(response)["meta"] == {"count": 1}


async def test_pagina_con_busqueda_y_alcance(monkeypatch):
    seen = []

    async def get_page(facility_ids, q, facility_id, limit, offset):
        seen.append((facility_ids, q, facility_id, limit, offset))
        return [make_child()], 41

    monkeypatch.setattr(childRepository, "get_page", get_page)
    response = await get_all_children_handler(SCOPE, 2, 10, "  ana  ", str(FACILITY))
    assert seen == [([FACILITY], "ana", FACILITY, 10, 20)]
    assert body(response)["meta"] == {"count": 1, "total": 41, "page": 2, "size": 10}


async def test_solo_page_usa_el_tamano_por_defecto(monkeypatch):
    seen = []

    async def get_page(facility_ids, q, facility_id, limit, offset):
        seen.append((facility_ids, q, facility_id, limit, offset))
        return [], 0

    monkeypatch.setattr(childRepository, "get_page", get_page)
    await get_all_children_handler(None, page=1)
    assert seen == [(None, None, None, 25, 25)]


async def test_facility_id_invalido_es_400(monkeypatch):
    monkeypatch.setattr(childRepository, "get_page", aforbid)
    response = await get_all_children_handler(None, 0, 10, None, "no-es-uuid")
    assert response.status_code == 400


async def test_sin_micro_redes_pagina_vacia_sin_consultar(monkeypatch):
    monkeypatch.setattr(childRepository, "get_page", aforbid)
    monkeypatch.setattr(childControlRepository, "get_page", aforbid)
    assert await childService.get_page(0, 10, scope=EMPTY) == ([], 0)
    assert await childControlService.get_page(None, None, None, 0, 10, EMPTY) == ([], 0)


async def test_controles_paginados_por_ninos_del_alcance(monkeypatch):
    child_id = uuid4()
    seen = []

    async def ids_in_scope(scope):
        return [child_id]

    async def get_page(c_id, service_id, status, child_ids, limit, offset):
        seen.append((c_id, status, child_ids, limit, offset))
        return [], 7

    monkeypatch.setattr(childService, "ids_in_scope", ids_in_scope)
    monkeypatch.setattr(childControlRepository, "get_page", get_page)
    response = await get_all_child_controls_handler(None, None, "completed", SCOPE, 1, 5)
    assert seen == [(None, "completed", [child_id], 5, 5)]
    assert body(response)["meta"] == {"count": 0, "total": 7, "page": 1, "size": 5}


async def test_controles_sin_parametros_sin_cambios(monkeypatch):
    async def get_all(child_id, service_id, status, child_ids=None):
        return []

    monkeypatch.setattr(childControlRepository, "get_all", get_all)
    monkeypatch.setattr(childControlRepository, "get_page", aforbid)
    response = await get_all_child_controls_handler(None, None, None, None)
    assert body(response)["meta"] == {"count": 0}

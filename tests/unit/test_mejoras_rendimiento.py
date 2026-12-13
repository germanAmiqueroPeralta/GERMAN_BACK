"""Mejoras de rendimiento y disponibilidad: cache de permisos, circuit breaker de HIS y
sincronizacion con HIS limitada por padre en el portal."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.core.db import sqlserver
from src.modules.permission.repositories.permission_repositories import permissionRepository
from src.modules.permission.services import permission_user_has_service as perms
from src.modules.portal.services import portal_overview_service as portal


# ---------- Cache de permisos ----------

@pytest.fixture
async def permission_queries(monkeypatch):
    calls = []

    async def user_codes(user_id):
        calls.append(user_id)
        return frozenset({"child.get", "child.post"})

    monkeypatch.setattr(permissionRepository, "user_codes", user_codes)
    await perms.invalidate_permission_cache()
    yield calls
    await perms.invalidate_permission_cache()


async def test_permisos_se_consultan_una_vez_y_se_reutilizan(permission_queries):
    user = uuid4()
    assert await perms.user_has(user, "child.get")
    assert await perms.user_has(user, "child.post")
    assert not await perms.user_has(user, "user.post")
    assert permission_queries == [user]


async def test_cada_usuario_tiene_su_propia_entrada(permission_queries):
    a, b = uuid4(), uuid4()
    await perms.user_has(a, "child.get")
    await perms.user_has(b, "child.get")
    assert permission_queries == [a, b]


async def test_el_cache_expira(permission_queries, monkeypatch):
    user = uuid4()
    await perms.user_has(user, "child.get")
    real = perms.time.monotonic
    monkeypatch.setattr(perms.time, "monotonic", lambda: real() + perms.CACHE_SECONDS + 1)
    await perms.user_has(user, "child.get")
    assert len(permission_queries) == 2


async def test_invalidar_obliga_a_consultar_de_nuevo(permission_queries):
    user = uuid4()
    await perms.user_has(user, "child.get")
    await perms.invalidate_permission_cache()
    await perms.user_has(user, "child.get")
    assert len(permission_queries) == 2


# ---------- Circuit breaker de HIS ----------

@pytest.fixture
def his(monkeypatch):
    monkeypatch.setattr(sqlserver.config, "mssql_user", "sicna")
    sqlserver.reset_breaker()
    calls = []

    def failing_fetch(query, params):
        calls.append(query)
        raise sqlserver.SqlServerUnavailableError("No se pudo conectar con HIS-MINSA (SQL Server)")

    monkeypatch.setattr(sqlserver, "_fetch", failing_fetch)
    yield calls
    sqlserver.reset_breaker()


async def test_tras_un_fallo_no_vuelve_a_esperar_a_his(his):
    with pytest.raises(sqlserver.SqlServerUnavailableError):
        await sqlserver.sqlserver_fetch("SELECT 1")
    assert not sqlserver.his_available()
    for _ in range(5):
        with pytest.raises(sqlserver.SqlServerUnavailableError, match="HIS-MINSA"):
            await sqlserver.sqlserver_fetch("SELECT 1")
    assert len(his) == 1  # solo el primer intento llego a SQL Server


async def test_pasado_el_tiempo_reintenta(his, monkeypatch):
    with pytest.raises(sqlserver.SqlServerUnavailableError):
        await sqlserver.sqlserver_fetch("SELECT 1")
    real = sqlserver.time.monotonic
    monkeypatch.setattr(sqlserver.time, "monotonic", lambda: real() + sqlserver.BREAKER_SECONDS + 1)
    with pytest.raises(sqlserver.SqlServerUnavailableError):
        await sqlserver.sqlserver_fetch("SELECT 1")
    assert len(his) == 2


async def test_una_respuesta_correcta_no_abre_el_breaker(monkeypatch):
    monkeypatch.setattr(sqlserver.config, "mssql_user", "sicna")
    sqlserver.reset_breaker()
    monkeypatch.setattr(sqlserver, "_fetch", lambda q, p: [{"ok": 1}])
    assert await sqlserver.sqlserver_fetch("SELECT 1 AS ok") == [{"ok": 1}]
    assert sqlserver.his_available()


async def test_sigue_bloqueando_escrituras(his):
    with pytest.raises(sqlserver.SqlServerReadOnlyError):
        await sqlserver.sqlserver_fetch("DELETE FROM dbo.MAESTRO_PACIENTE")
    assert his == []


# ---------- Sincronizacion con HIS desde el portal ----------

@pytest.fixture
def syncs(monkeypatch):
    calls = []

    async def fake_sync(guardian, *args, **kwargs):
        calls.append(guardian.id)
        return 0

    monkeypatch.setattr(portal, "safe_sync_from_his", fake_sync)
    portal._last_sync.clear()
    yield calls
    portal._last_sync.clear()


async def test_el_portal_sincroniza_con_his_una_vez_por_periodo(syncs):
    guardian = SimpleNamespace(id=uuid4(), user_id=uuid4())
    for _ in range(5):
        await portal.sync_from_his_if_due(guardian)
    assert syncs == [guardian.id]


async def test_cada_padre_se_sincroniza_por_separado(syncs):
    a, b = SimpleNamespace(id=uuid4(), user_id=uuid4()), SimpleNamespace(id=uuid4(), user_id=uuid4())
    await portal.sync_from_his_if_due(a)
    await portal.sync_from_his_if_due(b)
    assert syncs == [a.id, b.id]


async def test_vuelve_a_sincronizar_pasado_el_periodo(syncs, monkeypatch):
    guardian = SimpleNamespace(id=uuid4(), user_id=uuid4())
    await portal.sync_from_his_if_due(guardian)
    real = portal.time.monotonic
    monkeypatch.setattr(portal.time, "monotonic", lambda: real() + portal.SYNC_EVERY_SECONDS + 1)
    await portal.sync_from_his_if_due(guardian)
    assert syncs == [guardian.id, guardian.id]

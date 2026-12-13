"""Replica de lectura: cuando se usa, como vuelve a la principal y que consultas van a ella."""

import asyncio
import inspect

import pytest

from src.core.config.config import config
from src.core.db import connection
from src.modules.his.repositories import his_coverage_repository as coverage_repo


class FakeConn:
    def __init__(self, fail=False):
        self.fail = fail
        self.terminated = False

    async def execute(self, *args, **kwargs):
        if self.fail:
            raise OSError("sin respuesta")

    def terminate(self):
        self.terminated = True


class FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.released = []

    async def acquire(self, timeout=None):
        return self.conn

    async def release(self, conn):
        self.released.append(conn)

    async def close(self):
        self.closed = True


@pytest.fixture
def primary(monkeypatch):
    marker = object()

    async def get_connection():
        return marker

    monkeypatch.setattr(connection, "get_connection", get_connection)
    monkeypatch.setattr(connection, "_read_pool", None)
    monkeypatch.setattr(connection, "_read_pool_loop", None)
    monkeypatch.setattr(connection, "_read_down_until", 0.0)
    monkeypatch.setattr(config, "db_read_host", "replica.interna")
    return marker


def fake_create_pool(monkeypatch, pool=None, error=None):
    calls = []

    async def create_pool(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return pool

    monkeypatch.setattr(connection.asyncpg, "create_pool", create_pool)
    return calls


def test_sin_db_read_host_usa_la_principal(monkeypatch, primary):
    monkeypatch.setattr(config, "db_read_host", "")
    calls = fake_create_pool(monkeypatch)

    assert asyncio.run(connection.get_read_connection()) is primary
    assert calls == []


def test_con_replica_usa_su_propio_pool_de_solo_lectura(monkeypatch, primary):
    pool = FakePool(FakeConn())
    calls = fake_create_pool(monkeypatch, pool)

    async def run():
        conn = await connection.get_read_connection()
        assert conn is not primary
        await conn.close()

    asyncio.run(run())

    assert calls[0]["host"] == "replica.interna"
    assert calls[0]["server_settings"] == {"default_transaction_read_only": "on"}
    assert pool.released == [pool.conn]


def test_si_la_replica_no_conecta_usa_la_principal_y_espera_antes_de_reintentar(monkeypatch, primary):
    calls = fake_create_pool(monkeypatch, error=OSError("no hay ruta"))

    async def run():
        return [await connection.get_read_connection(), await connection.get_read_connection()]

    assert asyncio.run(run()) == [primary, primary]
    assert len(calls) == 1


def test_una_conexion_muerta_se_descarta_y_se_usa_la_principal(monkeypatch, primary):
    pool = FakePool(FakeConn(fail=True))
    fake_create_pool(monkeypatch, pool)

    assert asyncio.run(connection.get_read_connection()) is primary
    assert pool.conn.terminated
    assert pool.released == [pool.conn]


def test_close_pool_cierra_tambien_la_replica(monkeypatch, primary):
    pool = FakePool(FakeConn())
    monkeypatch.setattr(connection, "_read_pool", pool)
    monkeypatch.setattr(connection, "_pool", None)

    asyncio.run(connection.close_pool())

    assert pool.closed


def test_produccion_exige_tls_tambien_para_la_replica(monkeypatch):
    monkeypatch.setattr(config, "app_env", "production")
    monkeypatch.setattr(config, "dbhost", "127.0.0.1")
    monkeypatch.setattr(config, "db_sslmode", "prefer")
    monkeypatch.setattr(config, "db_read_host", "replica.interna")

    assert any("replica de lectura" in problem for problem in config.problems())


@pytest.mark.parametrize(
    "name", ["get_stats", "get_summary", "get_facilities", "get_children_coverage", "list_by_coverage"]
)
def test_las_lecturas_estadisticas_van_a_la_replica(name):
    assert "get_read_connection()" in inspect.getsource(getattr(coverage_repo, name))


@pytest.mark.parametrize(
    "name",
    ["start_run", "finish_run", "get_last_runs", "replace_snapshot", "get_documents_by_facilities",
     "get_program_links", "get_program_guardians"],
)
def test_escrituras_alcance_y_vinculos_siguen_en_la_principal(name):
    assert "get_read_connection" not in inspect.getsource(getattr(coverage_repo, name))

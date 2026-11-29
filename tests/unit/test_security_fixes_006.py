"""Correcciones de seguridad de la retro-spec 006 (P002, P003, P004, P005, P009).

Las dependencias de BD se reemplazan por dobles de prueba (monkeypatch): se valida solo la regla.
"""

import importlib
import json
import os
import re
from pathlib import Path
from typing import Optional, get_args
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError

from src.core.config.config import config
from src.core.security.access_error import AccessDeniedError
from src.core.security.jwt import create_mfa_token, decode_mfa_token
from src.modules.audit_log.domain.audit_log_domain import AUTH_EVENT_ACTIONS, AuditAction
from src.modules.auth.services import auth_mfa_service as mfa
from src.modules.permission.domain.permission_domain import Permission
from src.modules.permission.handlers.permission_delete_handler import delete_permission_handler
from src.modules.permission.repositories.permission_repositories import permissionRepository
from src.modules.permission.services.permissions_service import permissionService
from src.modules.user.domain.user_domain import User
from src.modules.user.domain.user_errors import UserValidationError
from src.modules.user.seeders import user_seeder

SRC = Path(__file__).resolve().parents[2] / "src"
update_module = importlib.import_module("src.modules.user.services.user_update_service")


# ---------- P003: PUT /users/{id} y la contrasena propia ----------

def make_user(**kw) -> User:
    base = dict(id=uuid4(), username="ana", password_hash="hash-viejo", role_id=uuid4(), full_name="Ana")
    return User(**{**base, **kw})


@pytest.fixture
def user_world(monkeypatch):
    calls = {"revoked": [], "temporary": []}

    async def allow(caller_id, target):
        return None

    async def fake_update(user):
        return user

    async def revoke(user_id, reason, keep=None):
        calls["revoked"].append((user_id, reason))
        return 1

    async def mark_temporary(user_id):
        calls["temporary"].append(user_id)

    monkeypatch.setattr(update_module, "ensure_can_manage", allow)
    monkeypatch.setattr(update_module.userRepository, "update", fake_update)
    monkeypatch.setattr(update_module.userRepository, "mark_temporary", mark_temporary)
    monkeypatch.setattr(update_module.sessionService, "revoke_all_of_user", revoke)
    return calls


class TestSelfPasswordChange:
    async def test_no_puede_cambiar_su_propia_contrasena_por_put_users(self, user_world):
        current = make_user()
        changed = make_user(id=current.id, role_id=current.role_id, password_hash="hash-nuevo")
        with pytest.raises(UserValidationError, match=r"PUT /api/auth/password"):
            await update_module.update(current.id, changed, current)
        assert user_world["revoked"] == []

    async def test_puede_editar_sus_otros_datos(self, user_world):
        current = make_user()
        changed = make_user(id=current.id, role_id=current.role_id, full_name="Ana Maria")
        updated = await update_module.update(current.id, changed, current)
        assert updated.full_name == "Ana Maria"
        assert user_world["revoked"] == []

    async def test_admin_restablece_la_de_otro_como_temporal(self, user_world):
        current = make_user()
        changed = make_user(id=current.id, role_id=current.role_id, password_hash="hash-nuevo")
        await update_module.update(uuid4(), changed, current)
        assert user_world["revoked"] == [(current.id, "password_reset")]
        assert user_world["temporary"] == [current.id]


# ---------- P004: el seeder no imprime contrasenas en produccion ----------

class FakeConn:
    async def fetchval(self, sql, *args):
        return None if sql.lstrip().startswith("SELECT") else uuid4()


ROLE_IDS = {"admin": uuid4(), "health_staff": uuid4(), "guardian": uuid4()}


class TestUserSeeder:
    async def test_produccion_no_imprime_contrasenas(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setattr(config, "app_env", "production")
        monkeypatch.setattr(user_seeder, "hash_password", lambda p: "hash")
        monkeypatch.setattr(user_seeder.tempfile, "tempdir", str(tmp_path))
        await user_seeder.seed_users(FakeConn(), ROLE_IDS)
        out = capsys.readouterr().out

        files = list(tmp_path.glob("sicna-seed-credentials-*.txt"))
        assert len(files) == 1
        lines = [l for l in files[0].read_text(encoding="utf-8").splitlines() if not l.startswith("#")]
        assert len(lines) == len(user_seeder.USERS)
        for line in lines:
            username, password = line.split("\t")
            assert password not in out
            assert password != next(u["password"] for u in user_seeder.USERS if u["username"] == username)
        for u in user_seeder.USERS:
            assert u["password"] not in out
        if os.name == "posix":
            assert files[0].stat().st_mode & 0o777 == 0o600

    async def test_desarrollo_mantiene_las_contrasenas_de_prueba(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setattr(config, "app_env", "development")
        monkeypatch.setattr(user_seeder, "hash_password", lambda p: "hash")
        monkeypatch.setattr(user_seeder.tempfile, "tempdir", str(tmp_path))
        await user_seeder.seed_users(FakeConn(), ROLE_IDS)
        assert list(tmp_path.glob("sicna-seed-credentials-*.txt")) == []
        assert "usuario creado: admin /" in capsys.readouterr().out


# ---------- P005: CRUD de permisos sin escalada y sin borrar permisos en uso ----------

@pytest.fixture
def permission_world(monkeypatch):
    held = Permission(id=uuid4(), code="child.get")
    other = Permission(id=uuid4(), code="user.delete")
    state = {"deleted": [], "updated": []}

    async def user_access(caller_id):
        return uuid4(), {held.id}

    async def user_codes(caller_id):
        return frozenset({held.code})

    async def get_by_id(permission_id):
        return {held.id: held, other.id: other}.get(permission_id)

    async def delete(permission_id):
        state["deleted"].append(permission_id)
        return state.get("delete_result", "deleted")

    async def update(permission):
        state["updated"].append(permission)
        return permission

    for name, fn in [("user_access", user_access), ("user_codes", user_codes), ("get_by_id", get_by_id),
                     ("delete", delete), ("update", update)]:
        monkeypatch.setattr(permissionRepository, name, fn)
    return held, other, state


class TestPermissionCrud:
    async def test_no_puede_borrar_un_permiso_que_no_tiene(self, permission_world):
        _, other, state = permission_world
        with pytest.raises(AccessDeniedError):
            await permissionService.delete(uuid4(), other.id)
        assert state["deleted"] == []

    async def test_no_puede_editar_un_permiso_que_no_tiene(self, permission_world):
        _, other, state = permission_world
        with pytest.raises(AccessDeniedError):
            await permissionService.update(uuid4(), Permission(id=other.id, code=other.code, description="x"), other)
        assert state["updated"] == []

    async def test_no_puede_renombrar_a_un_codigo_del_catalogo_que_no_tiene(self, permission_world):
        held, _, state = permission_world
        with pytest.raises(AccessDeniedError, match="role.delete"):
            await permissionService.update(uuid4(), Permission(id=held.id, code="role.delete"), held)
        assert state["updated"] == []

    async def test_puede_editar_la_descripcion_de_un_permiso_propio(self, permission_world):
        held, _, state = permission_world
        await permissionService.update(uuid4(), Permission(id=held.id, code=held.code, description="nueva"), held)
        assert state["updated"][0].description == "nueva"

    async def test_borrar_un_permiso_en_uso_devuelve_409(self, permission_world):
        held, _, state = permission_world
        state["delete_result"] = "in_use"
        response = await delete_permission_handler(uuid4(), str(held.id))
        assert response.status_code == 409
        assert "asignado a uno o mas roles" in json.loads(response.body)["msg"]

    async def test_la_restriccion_de_la_base_tambien_devuelve_409(self, permission_world, monkeypatch):
        held, _, _ = permission_world
        from asyncpg.exceptions import ForeignKeyViolationError

        async def delete(permission_id):
            raise ForeignKeyViolationError("role_permission_permission_id_fkey")

        monkeypatch.setattr(permissionRepository, "delete", delete)
        response = await delete_permission_handler(uuid4(), str(held.id))
        assert response.status_code == 409
        assert "asignado a uno o mas roles" in json.loads(response.body)["msg"]

    async def test_borrar_un_permiso_ajeno_devuelve_403(self, permission_world):
        _, other, _ = permission_world
        response = await delete_permission_handler(uuid4(), str(other.id))
        assert response.status_code == 403

    async def test_borrar_un_permiso_inexistente_devuelve_404(self, permission_world):
        response = await delete_permission_handler(uuid4(), str(uuid4()))
        assert response.status_code == 404


# ---------- Migracion 014: permisos en uso y grupo por defecto ----------

SQL_DIR = SRC / "core" / "db" / "sql"


def compact(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


class TestCatalogIntegritySchema:
    def test_init_sql_no_borra_permisos_en_cascada(self):
        sql = compact((SQL_DIR / "init.sql").read_text(encoding="utf-8"))
        assert "permission_id UUID NOT NULL REFERENCES permissions(id) ON DELETE RESTRICT" in sql
        assert "REFERENCES permissions(id) ON DELETE CASCADE" not in sql

    def test_init_sql_usa_el_grupo_por_defecto_del_dominio(self):
        from src.modules.care_service.domain.care_service_domain import DEFAULT_GROUP_NAME

        sql = (SQL_DIR / "init.sql").read_text(encoding="utf-8")
        assert f"group_name VARCHAR(150) NOT NULL DEFAULT '{DEFAULT_GROUP_NAME}'" in sql

    def test_migracion_014_cambia_la_fk_y_el_default(self):
        files = sorted((SQL_DIR / "migrations").glob("014_*.sql"))
        assert len(files) == 1
        sql = compact(files[0].read_text(encoding="utf-8"))
        assert sql.lstrip().startswith("--") and "BEGIN;" in sql and sql.rstrip().endswith("COMMIT;")
        assert "FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE RESTRICT" in sql
        assert "ALTER TABLE care_services ALTER COLUMN group_name SET DEFAULT 'DIRECTO'" in sql


# ---------- P002: el filtro action de /audit-logs acepta todos los eventos registrados ----------

def latest_log_auth_event_actions() -> set[str]:
    migrations = sorted((SRC / "core" / "db" / "sql" / "migrations").glob("*.sql"))
    defining = [m for m in migrations if "FUNCTION log_auth_event" in m.read_text(encoding="utf-8")]
    sql = defining[-1].read_text(encoding="utf-8")
    in_list = re.search(r"p_action NOT IN \((.*?)\)", sql, re.S).group(1)
    return set(re.findall(r"'([A-Z_]+)'", in_list))


class TestAuditActions:
    def test_coincide_con_la_funcion_sql_log_auth_event(self):
        assert set(AUTH_EVENT_ACTIONS) == latest_log_auth_event_actions()

    def test_incluye_todos_los_eventos_que_registra_el_codigo(self):
        used = set()
        for path in SRC.rglob("*.py"):
            used |= set(re.findall(r'log_auth_event\(\s*"([A-Z_]+)"', path.read_text(encoding="utf-8")))
        assert used and used <= set(get_args(AuditAction))

    @pytest.mark.parametrize("action", ["MFA_FAILED", "SESSION_IDLE", "SESSION_REVOKED", "ACCESS_DENIED", "INSERT"])
    def test_el_filtro_acepta_los_eventos(self, action):
        assert TypeAdapter(Optional[AuditAction]).validate_python(action) == action

    def test_el_filtro_rechaza_acciones_desconocidas(self):
        with pytest.raises(ValidationError):
            TypeAdapter(Optional[AuditAction]).validate_python("DROP")


# ---------- P009: mfa_token de un solo uso ----------

@pytest.fixture
def mfa_world(monkeypatch):
    sec = {"mfa_enabled": True, "mfa_secret": "sellado", "mfa_last_step": 100, "mfa_recovery_codes": ["a", "b"]}
    calls = []

    async def security(user_id):
        return sec

    async def set_mfa_step(user_id, step, expected=None):
        calls.append((step, expected))
        return True

    monkeypatch.setattr(mfa.userService, "security", security)
    monkeypatch.setattr(mfa.userService, "set_mfa_step", set_mfa_step)
    monkeypatch.setattr(mfa, "open_sealed", lambda key, value, ctx: "secreto")
    monkeypatch.setattr(mfa.totp, "verify", lambda secret, code, last: 101)
    return sec, calls


class TestMfaTokenSingleUse:
    def test_el_token_lleva_el_estado_firmado(self):
        token = create_mfa_token("user-1", {"mls": 100, "mrc": 2})
        assert mfa.expected_state(decode_mfa_token(token)) == (100, 2)

    def test_token_sin_estado_se_rechaza(self):
        with pytest.raises(mfa.MfaTokenUsedError):
            mfa.expected_state(decode_mfa_token(create_mfa_token("user-1")))

    async def test_codigo_valido_con_estado_vigente(self, mfa_world):
        sec, calls = mfa_world
        assert await mfa.verify_code(uuid4(), "123456", (100, 2)) is True
        assert calls == [(101, (100, 2))]

    async def test_token_ya_usado_se_rechaza(self, mfa_world):
        sec, calls = mfa_world
        sec["mfa_last_step"] = 101  # el primer uso avanzo el paso
        with pytest.raises(mfa.MfaTokenUsedError):
            await mfa.verify_code(uuid4(), "654321", (100, 2))
        assert calls == []

    async def test_token_usado_con_codigo_de_respaldo_se_rechaza(self, mfa_world):
        sec, calls = mfa_world
        sec["mfa_recovery_codes"] = ["b"]
        with pytest.raises(mfa.MfaTokenUsedError):
            await mfa.verify_code(uuid4(), "654321", (100, 2))

    def test_login_state(self):
        assert mfa.login_state({"mfa_last_step": None, "mfa_recovery_codes": []}) == {"mls": None, "mrc": 0}

"""Spec 007 - Alcance territorial: reglas puras de TerritorialScope, su calculo y la dependencia de FastAPI.

Sin BD: los servicios de otros modulos se reemplazan por dobles (monkeypatch).
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.core.security import territorial_scope_guard
from src.core.security.territorial_scope import TerritorialScope, build_scope, scope_or_all
from src.modules.health_facility.services.health_facilities_service import healthFacilityService
from src.modules.role.services.roles_service import roleService
from src.modules.user.services.users_service import userService
from src.modules.user_region.services import user_region_scope_service
from src.modules.user_region.services.user_regions_service import userRegionService

REGION_A, REGION_B = uuid4(), uuid4()
FAC_A1, FAC_A2, FAC_B = uuid4(), uuid4(), uuid4()
FACILITIES = [
    SimpleNamespace(id=FAC_A1, region_id=REGION_A, his_id=101),
    SimpleNamespace(id=FAC_A2, region_id=REGION_A, his_id=None),  # sin codigo de HIS
    SimpleNamespace(id=FAC_B, region_id=REGION_B, his_id=201),
]


class TestBuildScope:
    def test_admin_ve_toda_la_red(self):
        scope = build_scope("admin", [], FACILITIES)
        assert scope.unrestricted and not scope.is_empty
        assert scope.facility_filter is None and scope.his_facility_filter is None
        assert scope.allows_facility(FAC_B) and scope.allows_his_facility(999)

    def test_health_staff_solo_sus_micro_redes_y_establecimientos(self):
        scope = build_scope("health_staff", [REGION_A], FACILITIES)
        assert not scope.unrestricted
        assert scope.region_ids == {REGION_A}
        assert scope.facility_ids == {FAC_A1, FAC_A2}
        assert scope.his_facility_ids == {101}
        assert scope.allows_facility(FAC_A2) and not scope.allows_facility(FAC_B)
        assert scope.allows_his_facility(101) and not scope.allows_his_facility(201)
        assert sorted(scope.facility_filter, key=str) == sorted([FAC_A1, FAC_A2], key=str)
        assert scope.his_facility_filter == [101]

    def test_sin_micro_redes_falla_cerrado(self):
        scope = build_scope("health_staff", [], FACILITIES)
        assert scope.is_empty
        assert scope.facility_filter == [] and scope.his_facility_filter == []
        assert not scope.allows_facility(FAC_A1) and not scope.allows_facility(None)

    def test_micro_red_sin_establecimientos_no_es_vacio_pero_no_ve_nada(self):
        scope = build_scope("health_staff", [uuid4()], FACILITIES)
        assert not scope.is_empty
        assert scope.facility_filter == []

    def test_otros_roles_tambien_quedan_restringidos(self):
        assert build_scope("guardian", [], FACILITIES).is_empty
        assert build_scope(None, [REGION_B], FACILITIES).facility_ids == {FAC_B}

    def test_llamadas_internas_sin_alcance_equivalen_a_toda_la_red(self):
        assert scope_or_all(None).unrestricted
        restricted = TerritorialScope.nothing()
        assert scope_or_all(restricted) is restricted


def patch_user(monkeypatch, user, role_name):
    async def get_user(user_id):
        return user

    async def get_role(role_id):
        return SimpleNamespace(name=role_name) if role_name else None

    async def by_regions(region_ids):
        return [f for f in FACILITIES if f.region_id in region_ids]

    monkeypatch.setattr(userService, "get_by_id", get_user)
    monkeypatch.setattr(roleService, "get_by_id", get_role)
    monkeypatch.setattr(healthFacilityService, "get_by_regions", by_regions)


class TestScopeOf:
    async def test_admin(self, monkeypatch):
        patch_user(monkeypatch, SimpleNamespace(active=True, role_id=uuid4(), region_ids=[]), "admin")
        assert (await user_region_scope_service.scope_of(uuid4())).unrestricted

    async def test_health_staff_con_micro_red(self, monkeypatch):
        patch_user(monkeypatch, SimpleNamespace(active=True, role_id=uuid4(), region_ids=[REGION_B]), "health_staff")
        scope = await user_region_scope_service.scope_of(uuid4())
        assert scope.facility_ids == {FAC_B} and scope.his_facility_ids == {201}

    async def test_health_staff_sin_micro_red(self, monkeypatch):
        patch_user(monkeypatch, SimpleNamespace(active=True, role_id=uuid4(), region_ids=[]), "health_staff")
        assert (await user_region_scope_service.scope_of(uuid4())).is_empty

    async def test_usuario_inexistente_o_inactivo_no_ve_nada(self, monkeypatch):
        patch_user(monkeypatch, None, "admin")
        assert (await user_region_scope_service.scope_of(uuid4())).is_empty
        patch_user(monkeypatch, SimpleNamespace(active=False, role_id=uuid4(), region_ids=[REGION_A]), "admin")
        assert (await user_region_scope_service.scope_of(uuid4())).is_empty


class TestDependency:
    async def test_sin_usuario_401(self):
        request = SimpleNamespace(state=SimpleNamespace())
        with pytest.raises(HTTPException) as exc:
            await territorial_scope_guard.territorial_scope(request)
        assert exc.value.status_code == 401

    async def test_usa_el_usuario_de_la_sesion(self, monkeypatch):
        user_id = uuid4()
        seen = []

        async def scope_of(uid):
            seen.append(uid)
            return TerritorialScope.nothing()

        monkeypatch.setattr(userRegionService, "scope_of", scope_of)
        request = SimpleNamespace(state=SimpleNamespace(user={"sub": str(user_id)}))
        assert (await territorial_scope_guard.territorial_scope(request)).is_empty
        assert seen == [user_id]

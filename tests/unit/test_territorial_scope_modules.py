"""Spec 007 - Alcance territorial aplicado en los modulos: 404 fuera de alcance, 403 al crear en un
establecimiento ajeno, listas vacias sin micro redes, admin sin cambios, jerarquia en /user-regions y
que cada ruta afectada declare la dependencia `territorial_scope`.

Sin BD: los repositorios y servicios de otros modulos se reemplazan por dobles (monkeypatch).
"""

import json
from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute

from src.core.security.access_error import AccessDeniedError
from src.modules.child import child_route
from src.modules.child_control import child_control_route
from src.modules.child_guardian import child_guardian_route
from src.modules.claim import claim_route
from src.modules.claim_evidence import claim_evidence_route
from src.modules.guardian import guardian_route
from src.modules.guardian_his_child import guardian_his_child_route
from src.modules.his import his_route
from src.core.security.territorial_scope import TerritorialScope
from src.core.security.territorial_scope_guard import territorial_scope
from src.modules.child.domain.child_domain import Child
from src.modules.child.handlers.child_create_handler import ChildCreateRequest, create_child_handler
from src.modules.child.handlers.child_get_by_id_handler import get_child_by_id_handler
from src.modules.child.repositories.child_repositories import childRepository
from src.modules.child.services.children_service import childService
from src.modules.child_control.domain.child_control_domain import ChildControl
from src.modules.child_control.domain.child_control_errors import ChildControlValidationError
from src.modules.child_control.repositories.child_control_repositories import childControlRepository
from src.modules.child_control.services.child_controls_service import childControlService
from src.modules.child_guardian.repositories.child_guardian_repositories import childGuardianRepository
from src.modules.child_guardian.services.child_guardians_service import childGuardianService
from src.modules.claim.domain.claim_domain import Claim
from src.modules.claim.domain.claim_errors import ClaimValidationError
from src.modules.claim.repositories.claim_repositories import claimRepository
from src.modules.claim.services.claims_service import claimService
from src.modules.claim_evidence.handlers.claim_evidence_download_handler import download_claim_evidence_handler
from src.modules.claim_evidence.repositories.claim_evidence_repositories import claimEvidenceRepository
from src.modules.claim_evidence.services.claim_evidences_service import claimEvidenceService
from src.modules.guardian.repositories.guardian_repositories import guardianRepository
from src.modules.guardian.services import guardian_pending_link_service
from src.modules.guardian.services.guardians_service import guardianService
from src.modules.guardian_his_child.domain.guardian_his_child_domain import GuardianHisChild
from src.modules.guardian_his_child.domain.guardian_his_child_errors import GuardianHisChildValidationError
from src.modules.guardian_his_child.handlers.guardian_his_child_handlers import (
    GuardianHisChildUpdateRequest,
    guardianHisChildHandler,
)
from src.modules.guardian_his_child.repositories.guardian_his_child_repositories import guardianHisChildRepository
from src.modules.guardian_his_child.services.guardian_his_children_service import guardianHisChildService
from src.modules.his.handlers import his_population_handlers
from src.modules.his.handlers.his_handlers import child_handler
from src.modules.his.repositories import his_coverage_repository, his_population_repository
from src.modules.his.services import his_coverage_service, his_population_service
from src.modules.his.services.his_population_service import ListQuery
from src.modules.his.services.his_service import hisService
from src.modules.user.services import users_service
from src.modules.user_region.domain.user_region_domain import UserRegion
from src.modules.user_region.handlers.user_region_create_handler import UserRegionCreateRequest, create_user_region_handler
from src.modules.user_region.handlers.user_region_delete_handler import delete_user_region_handler
from src.modules.user_region.repositories.user_region_repositories import userRegionRepository
from src.modules.user_region.services import user_region_create_service, user_region_delete_service

FAC_A, FAC_B = uuid4(), uuid4()
SCOPE_A = TerritorialScope(
    unrestricted=False, region_ids=frozenset({uuid4()}), facility_ids=frozenset({FAC_A}), his_facility_ids=frozenset({101})
)
EMPTY = TerritorialScope.nothing()
ADMIN = TerritorialScope.everything()


def body(response) -> dict:
    return json.loads(response.body)


def make_child(facility_id, **kw) -> Child:
    base = dict(
        id=uuid4(), padron_code="P-1", first_names="Ana", last_names="Quispe",
        birth_date=date.today() - timedelta(days=60), health_facility_id=facility_id,
    )
    return Child(**{**base, **kw})


def forbid(*_args, **_kwargs):
    raise AssertionError("no deberia consultarse")


async def aforbid(*_args, **_kwargs):
    forbid()


@pytest.fixture
def children(monkeypatch):
    """Dos ninos: uno del establecimiento A (en alcance) y otro del B (fuera)."""
    child_a, child_b = make_child(FAC_A), make_child(FAC_B)
    items = {child_a.id: child_a, child_b.id: child_b}

    async def get_by_id(child_id):
        return items.get(child_id)

    async def ids_by_facilities(facility_ids):
        return [c.id for c in items.values() if c.health_facility_id in facility_ids]

    monkeypatch.setattr(childRepository, "get_by_id", get_by_id)
    monkeypatch.setattr(childRepository, "ids_by_facilities", ids_by_facilities)
    return child_a, child_b


# ---------- Ninos ----------

class TestChild:
    async def test_por_id_fuera_de_alcance_es_404(self, children):
        child_a, child_b = children
        assert await childService.get_by_id(child_a.id, SCOPE_A) is child_a
        assert await childService.get_by_id(child_b.id, SCOPE_A) is None
        response = await get_child_by_id_handler(str(child_b.id), SCOPE_A)
        assert response.status_code == 404 and body(response)["msg"] == "Nino no encontrado"

    async def test_admin_y_llamadas_internas_sin_cambios(self, children):
        _, child_b = children
        assert await childService.get_by_id(child_b.id, ADMIN) is child_b
        assert await childService.get_by_id(child_b.id) is child_b

    async def test_lista_filtra_por_establecimientos_del_alcance(self, monkeypatch):
        seen = []

        async def get_all(facility_ids=None):
            seen.append(facility_ids)
            return []

        monkeypatch.setattr(childRepository, "get_all", get_all)
        await childService.get_all(SCOPE_A)
        await childService.get_all(ADMIN)
        assert seen == [[FAC_A], None]

    async def test_sin_micro_redes_lista_vacia_sin_consultar(self, monkeypatch):
        monkeypatch.setattr(childRepository, "get_all", aforbid)
        assert await childService.get_all(EMPTY) == []
        assert await childService.ids_in_scope(EMPTY) == []

    async def test_borrar_fuera_de_alcance_no_borra(self, children, monkeypatch):
        _, child_b = children
        monkeypatch.setattr(childRepository, "delete", aforbid)
        assert await childService.delete(child_b.id, SCOPE_A) == "not_found"

    async def test_crear_en_establecimiento_ajeno_es_403(self, monkeypatch):
        monkeypatch.setattr(childRepository, "create", aforbid)
        request = SimpleNamespace(state=SimpleNamespace(user={"sub": str(uuid4())}))
        payload = ChildCreateRequest(
            padron_code="P-9", first_names="Luis", last_names="Rojas",
            birth_date=date.today() - timedelta(days=10), health_facility_id=FAC_B,
        )
        response = await create_child_handler(request, payload, SCOPE_A)
        assert response.status_code == 403
        assert "fuera de tus micro redes" in body(response)["msg"]

    async def test_mover_a_establecimiento_ajeno_es_403(self, children):
        child_a, _ = children
        moved = make_child(FAC_B, id=child_a.id)
        with pytest.raises(AccessDeniedError):
            await childService.update(moved, child_a, SCOPE_A)


# ---------- Controles CRED y vinculos ----------

class TestChildControlAndLinks:
    async def test_control_de_nino_ajeno_es_no_encontrado(self, children, monkeypatch):
        child_a, child_b = children
        control = ChildControl(id=uuid4(), child_id=child_b.id, service_id=uuid4())

        async def get_by_id(control_id):
            return control

        monkeypatch.setattr(childControlRepository, "get_by_id", get_by_id)
        monkeypatch.setattr(childControlRepository, "delete", aforbid)
        assert await childControlService.get_by_id(control.id, SCOPE_A) is None
        assert await childControlService.get_by_id(control.id, ADMIN) is control
        assert await childControlService.delete(control.id, SCOPE_A) == "not_found"

    async def test_lista_de_controles_por_ninos_del_alcance(self, children, monkeypatch):
        child_a, _ = children
        seen = []

        async def get_all(child_id, service_id, status, child_ids=None):
            seen.append(child_ids)
            return []

        monkeypatch.setattr(childControlRepository, "get_all", get_all)
        await childControlService.get_all(None, None, None, SCOPE_A)
        await childControlService.get_all(None, None, None, ADMIN)
        assert seen == [[child_a.id], None]
        monkeypatch.setattr(childControlRepository, "get_all", aforbid)
        assert await childControlService.get_all(None, None, None, EMPTY) == []

    async def test_crear_control_para_nino_ajeno_es_400(self, children, monkeypatch):
        _, child_b = children
        monkeypatch.setattr(childControlRepository, "create", aforbid)
        control = ChildControl(id=uuid4(), child_id=child_b.id, service_id=uuid4())
        with pytest.raises(ChildControlValidationError, match="no existe"):
            await childControlService.create(control, SCOPE_A)

    async def test_vinculo_de_nino_ajeno_no_existe(self, children, monkeypatch):
        _, child_b = children
        monkeypatch.setattr(childGuardianRepository, "get_by_id", aforbid)
        monkeypatch.setattr(childGuardianRepository, "delete", aforbid)
        assert await childGuardianService.get_by_id(child_b.id, uuid4(), SCOPE_A) is None
        assert await childGuardianService.delete(child_b.id, uuid4(), SCOPE_A) == "not_found"


# ---------- Padres y vinculos pendientes ----------

class TestGuardian:
    async def test_sin_ninos_en_alcance_no_hay_padres(self, monkeypatch):
        monkeypatch.setattr(guardianRepository, "get_all", aforbid)
        monkeypatch.setattr(guardianRepository, "get_pending_links", aforbid)
        assert await guardianService.get_all(EMPTY) == []
        assert await guardian_pending_link_service.get_pending_links(EMPTY) == []

    async def test_padre_sin_hijos_en_el_territorio_es_404(self, children, monkeypatch):
        guardian = SimpleNamespace(id=uuid4())
        seen = []

        async def get_by_id(guardian_id):
            return guardian

        async def is_linked_to(guardian_id, child_ids, his_documents):
            seen.append((child_ids, his_documents))
            return False

        async def documents_in_scope(scope):
            return ["12345678"]

        monkeypatch.setattr(guardianRepository, "get_by_id", get_by_id)
        monkeypatch.setattr(guardianRepository, "is_linked_to", is_linked_to)
        monkeypatch.setattr(guardianRepository, "delete", aforbid)
        monkeypatch.setattr(hisService, "documents_in_scope", documents_in_scope)
        assert await guardianService.get_by_id(guardian.id, SCOPE_A) is None
        assert await guardianService.delete(guardian.id, SCOPE_A) == "not_found"
        assert seen[0] == ([children[0].id], ["12345678"])
        assert await guardianService.get_by_id(guardian.id, ADMIN) is guardian

    async def test_aprobar_vinculo_de_nino_ajeno_no_existe(self, children, monkeypatch):
        _, child_b = children
        monkeypatch.setattr(guardianRepository, "approve_pending_link", aforbid)
        monkeypatch.setattr(guardianRepository, "reject_pending_link", aforbid)
        assert not await guardian_pending_link_service.approve_pending_link("sicna", uuid4(), str(child_b.id), uuid4(), SCOPE_A)
        assert not await guardian_pending_link_service.reject_pending_link("sicna", uuid4(), str(child_b.id), None, SCOPE_A)


# ---------- Vinculos padre - nino de HIS (/guardian-his-children) ----------

DOC_IN, DOC_OUT = "11111111", "22222222"


@pytest.fixture
def his_links(monkeypatch):
    """Un nino de HIS del establecimiento 101 (en alcance) y otro de uno ajeno; HIS en vivo y cobertura."""
    guardian_id = uuid4()
    links = {d: GuardianHisChild(guardian_id=guardian_id, document_number=d, birth_date=date(2025, 1, 1)) for d in (DOC_IN, DOC_OUT)}
    seen = {"get_all": [], "filter": []}

    async def documents_in_scope(scope):
        if scope is None or scope.unrestricted:
            return None
        return [DOC_IN] if scope.his_facility_ids else []

    async def filter_documents(documents, scope):
        seen["filter"].append(list(documents))
        if scope is None or scope.unrestricted:
            return list(documents)
        return [d for d in documents if d == DOC_IN and scope.his_facility_ids]

    async def get_all(guardian_id_, document_number, documents=None):
        seen["get_all"].append(documents)
        return [l for d, l in links.items() if (document_number is None or d == document_number)
                and (documents is None or d in documents)]

    monkeypatch.setattr(hisService, "documents_in_scope", documents_in_scope)
    monkeypatch.setattr(hisService, "filter_documents", filter_documents)
    monkeypatch.setattr(guardianHisChildRepository, "get_all", get_all)
    return guardian_id, seen


class TestGuardianHisChild:
    async def test_lista_filtrada_en_sql_por_documentos_del_alcance(self, his_links):
        guardian_id, seen = his_links
        links = await guardianHisChildService.get_all(guardian_id, None, SCOPE_A)
        assert [l.document_number for l in links] == [DOC_IN]
        assert len(await guardianHisChildService.get_all(guardian_id, None, ADMIN)) == 2
        assert len(await guardianHisChildService.get_all(guardian_id, None)) == 2  # llamadas internas (portal)
        assert seen["get_all"] == [[DOC_IN], None, None]

    async def test_sin_micro_redes_lista_vacia_sin_consultar(self, monkeypatch):
        async def documents_in_scope(scope):
            return []

        monkeypatch.setattr(hisService, "documents_in_scope", documents_in_scope)
        monkeypatch.setattr(guardianHisChildRepository, "get_all", aforbid)
        assert await guardianHisChildService.get_all(None, None, EMPTY) == []

    async def test_por_id_fuera_de_alcance_es_404(self, his_links, monkeypatch):
        guardian_id, _ = his_links
        monkeypatch.setattr(guardianHisChildRepository, "update", aforbid)
        assert await guardianHisChildService.get_by_id(guardian_id, DOC_OUT, SCOPE_A) is None
        assert (await guardianHisChildService.get_by_id(guardian_id, DOC_IN, SCOPE_A)).document_number == DOC_IN
        assert (await guardianHisChildService.get_by_id(guardian_id, DOC_OUT, ADMIN)).document_number == DOC_OUT
        response = await guardianHisChildHandler.update(
            str(guardian_id), DOC_OUT, GuardianHisChildUpdateRequest(relationship="Padre"), SCOPE_A
        )
        assert response.status_code == 404 and body(response)["msg"] == "Vinculo no encontrado"

    async def test_borrar_fuera_de_alcance_es_404_y_no_excluye(self, his_links, monkeypatch):
        guardian_id, _ = his_links
        monkeypatch.setattr(guardianHisChildRepository, "delete", aforbid)
        monkeypatch.setattr(guardianHisChildService, "add_exclusion", aforbid)
        assert await guardianHisChildService.delete(guardian_id, DOC_OUT, SCOPE_A) == "not_found"
        response = await guardianHisChildHandler.delete(str(guardian_id), DOC_OUT, None, EMPTY)
        assert response.status_code == 404

    async def test_crear_con_nino_ajeno_es_como_inexistente(self, his_links, monkeypatch):
        guardian_id, _ = his_links

        async def get_by_id(_id):
            return SimpleNamespace(id=guardian_id, active=True)

        monkeypatch.setattr(guardianService, "get_by_id", get_by_id)
        monkeypatch.setattr(hisService, "find_child", aforbid)
        monkeypatch.setattr(guardianHisChildRepository, "create", aforbid)
        link = GuardianHisChild(guardian_id=guardian_id, document_number=DOC_OUT, birth_date=date(2025, 1, 1))
        with pytest.raises(GuardianHisChildValidationError, match="No hay ningun nino"):
            await guardianHisChildService.create(link, SCOPE_A)


# ---------- Reclamos y evidencias ----------

def make_claim(**kw) -> Claim:
    base = dict(id=uuid4(), child_id=None, requester_user_id=uuid4(), requester_dni="12345678",
                child_identifier="X", message="Falta una vacuna")
    return Claim(**{**base, **kw})


class TestClaims:
    async def test_reclamo_de_nino_ajeno_es_no_encontrado(self, children, monkeypatch):
        _, child_b = children
        claim = make_claim(child_id=child_b.id)

        async def get_by_id(claim_id):
            return claim

        monkeypatch.setattr(claimRepository, "get_by_id", get_by_id)
        monkeypatch.setattr(claimRepository, "delete", aforbid)
        assert await claimService.get_by_id(claim.id, SCOPE_A) is None
        assert await claimService.delete(claim.id, SCOPE_A) == "not_found"
        assert await claimService.get_by_id(claim.id, ADMIN) is claim

    async def test_reclamo_de_nino_de_his_segun_su_establecimiento(self, monkeypatch):
        async def filter_documents(documents, scope):
            return [d for d in documents if d == "11111111"]

        monkeypatch.setattr(hisService, "filter_documents", filter_documents)
        visible, hidden = make_claim(his_document="11111111"), make_claim(his_document="22222222")
        for claim in (visible, hidden):
            async def get_by_id(claim_id, claim=claim):
                return claim
            monkeypatch.setattr(claimRepository, "get_by_id", get_by_id)
            found = await claimService.get_by_id(claim.id, SCOPE_A)
            assert (found is claim) == (claim is visible)

    async def test_lista_filtra_por_ninos_del_alcance(self, children, monkeypatch):
        seen = []

        async def get_all(child_id, requester, status, his_document=None, child_ids=None, his_documents=None):
            seen.append((child_ids, his_documents))
            return []

        async def documents_in_scope(scope):
            return ["11111111"] if scope.his_facility_ids else []

        monkeypatch.setattr(claimRepository, "get_all", get_all)
        monkeypatch.setattr(hisService, "documents_in_scope", documents_in_scope)
        await claimService.get_all(None, None, None, scope=SCOPE_A)
        await claimService.get_all(None, None, None)
        assert seen == [([children[0].id], ["11111111"]), (None, None)]
        monkeypatch.setattr(claimRepository, "get_all", aforbid)
        assert await claimService.get_all(None, None, None, scope=EMPTY) == []

    async def test_crear_reclamo_de_nino_de_his_ajeno_es_400(self, monkeypatch):
        async def filter_documents(documents, scope):
            return []

        monkeypatch.setattr(hisService, "filter_documents", filter_documents)
        monkeypatch.setattr(claimRepository, "create", aforbid)
        with pytest.raises(ClaimValidationError, match="no existe"):
            await claimService.create(make_claim(his_document="22222222"), SCOPE_A)

    async def test_descarga_de_evidencia_de_reclamo_ajeno_es_404(self, children, monkeypatch):
        _, child_b = children
        claim = make_claim(child_id=child_b.id)
        evidence = SimpleNamespace(id=uuid4(), claim_id=claim.id, mime_type="application/pdf", original_name="a.pdf")

        async def evidence_by_id(evidence_id):
            return evidence

        async def claim_by_id(claim_id):
            return claim

        monkeypatch.setattr(claimEvidenceRepository, "get_by_id", evidence_by_id)
        monkeypatch.setattr(claimRepository, "get_by_id", claim_by_id)
        monkeypatch.setattr(claimEvidenceService, "verified_content", aforbid)
        monkeypatch.setattr(claimEvidenceRepository, "delete", aforbid)
        response = await download_claim_evidence_handler(str(evidence.id), SCOPE_A)
        assert response.status_code == 404 and body(response)["msg"] == "Evidencia no encontrada"
        assert await claimEvidenceService.delete(evidence.id, SCOPE_A) == "not_found"
        monkeypatch.setattr(claimEvidenceRepository, "get_all", aforbid)
        assert await claimEvidenceService.get_all(claim.id, SCOPE_A) == []


# ---------- HIS ----------

class TestHis:
    async def test_sin_establecimientos_his_no_consulta_his(self, monkeypatch):
        monkeypatch.setattr(his_population_repository, "list_children", aforbid)
        monkeypatch.setattr(his_coverage_repository, "list_by_coverage", aforbid)
        monkeypatch.setattr(his_population_repository, "get_children_by_documents", aforbid)
        data = await his_population_service.list_children(ListQuery(), 0, 25, EMPTY)
        assert data["children"] == [] and data["total"] == 0
        assert await his_population_service.facilities(EMPTY) == []
        assert await hisService.filter_documents(["12345678"], EMPTY) == []
        assert await hisService.documents_in_scope(EMPTY) == []

    async def test_filtro_por_establecimiento_ajeno_devuelve_vacio(self, monkeypatch):
        monkeypatch.setattr(his_population_repository, "list_children", aforbid)
        data = await his_population_service.list_children(ListQuery(facility_id=201), 0, 25, SCOPE_A)
        assert data["children"] == []

    async def test_lista_pasa_los_establecimientos_del_alcance_a_his(self, monkeypatch):
        seen = []

        async def list_children(filters, today, offset, limit):
            seen.append(filters.facility_ids)
            return [], 0

        monkeypatch.setattr(his_population_repository, "list_children", list_children)
        await his_population_service.list_children(ListQuery(), 0, 25, SCOPE_A)
        await his_population_service.list_children(ListQuery(), 0, 25, ADMIN)
        assert seen == [[101], None]

    async def test_nino_de_his_de_otro_establecimiento_es_404(self, monkeypatch):
        async def by_documents(documents):
            return {"12345678": {"Id_Establecimiento": 201}}

        monkeypatch.setattr(his_population_repository, "get_children_by_documents", by_documents)
        monkeypatch.setattr(hisService, "followup", aforbid)
        response = await child_handler("12345678", SCOPE_A)
        assert response.status_code == 404

    async def test_resumen_restringido_sin_atenciones_de_toda_la_red(self, monkeypatch):
        seen = []

        async def get_summary(today, facility_ids=None):
            seen.append(facility_ids)
            return {"children": 0}

        async def status():
            return {}

        monkeypatch.setattr(his_coverage_repository, "get_summary", get_summary)
        monkeypatch.setattr(his_coverage_service, "status", status)
        monkeypatch.setattr(his_population_service, "attentions_by_month", aforbid)
        response = await his_population_handlers.summary_handler(SCOPE_A)
        assert response.status_code == 200
        assert body(response)["data"]["attentions_by_month"] == {}
        assert seen == [[101]]


# ---------- Jerarquia en /user-regions (brecha de 006) ----------

class TestUserRegionHierarchy:
    @pytest.fixture
    def target(self, monkeypatch):
        user = SimpleNamespace(id=uuid4(), role_id=uuid4())

        async def get_by_id(user_id):
            return user

        async def deny(caller_id, target_user):
            raise AccessDeniedError("No puedes modificar a un usuario con mas permisos que tu")

        monkeypatch.setattr(users_service.userService, "get_by_id", get_by_id)
        monkeypatch.setattr(user_region_create_service, "ensure_can_manage", deny)
        monkeypatch.setattr(user_region_delete_service, "ensure_can_manage", deny)
        monkeypatch.setattr(userRegionRepository, "create", aforbid)
        monkeypatch.setattr(userRegionRepository, "delete", aforbid)
        return user

    async def test_asignar_a_usuario_con_mas_permisos_es_403(self, target):
        response = await create_user_region_handler(UserRegionCreateRequest(user_id=target.id, region_id=uuid4()), uuid4())
        assert response.status_code == 403
        assert "mas permisos" in body(response)["msg"]

    async def test_quitar_a_usuario_con_mas_permisos_es_403(self, target):
        response = await delete_user_region_handler(str(target.id), str(uuid4()), uuid4())
        assert response.status_code == 403

    async def test_sin_quien_llama_no_valida_jerarquia(self, target, monkeypatch):
        async def create(user_region):
            return user_region

        async def role(role_id):
            return SimpleNamespace(name="health_staff")

        async def region(region_id):
            return SimpleNamespace(active=True)

        monkeypatch.setattr(userRegionRepository, "create", create)
        monkeypatch.setattr(user_region_create_service.roleService, "get_by_id", role)
        monkeypatch.setattr(user_region_create_service.regionService, "get_by_id", region)
        created = await user_region_create_service.create(UserRegion(user_id=target.id, region_id=uuid4()))
        assert created.user_id == target.id


# ---------- Todas las rutas con datos territoriales declaran el alcance ----------

SCOPED_ROUTERS = [child_route.router, child_control_route.router, child_guardian_route.router, guardian_route.router,
                  guardian_his_child_route.router, claim_route.router, claim_evidence_route.router]
SCOPED_HIS = {
    "/his/children", "/his/children/followup", "/his/children/export", "/his/guardians",
    "/his/facilities", "/his/stats", "/his/summary", "/his/children/lookup",
    "/his/children/{document_number}", "/his/guardians/{guardian_id}",
}


def dependency_calls(dependant) -> set:
    calls = {dependant.call}
    for sub in dependant.dependencies:
        calls |= dependency_calls(sub)
    return calls


def scoped_routes() -> list[APIRoute]:
    routes = [r for router in SCOPED_ROUTERS for r in router.routes if not (r.path == "/guardians" and "POST" in r.methods)]
    return routes + [r for r in his_route.router.routes if r.path in SCOPED_HIS]


def test_hay_rutas_con_alcance():
    assert len(scoped_routes()) >= 39


@pytest.mark.parametrize("route", scoped_routes(), ids=lambda r: f"{sorted(r.methods)[0]} {r.path}")
def test_ruta_declara_alcance_territorial(route):
    assert territorial_scope in dependency_calls(route.dependant), f"{route.path} no aplica el alcance territorial"

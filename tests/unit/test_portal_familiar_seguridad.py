"""Spec 004 (portal familiar): registro sin toma de cuenta ajena (P002), estado coherente del vinculo
(P003), linked_by en la auto-vinculacion con HIS (P007) y autorizacion del overview (P006).

Sin BD: los repositorios y servicios de otros modulos se reemplazan por dobles en memoria (monkeypatch).
"""

from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.care_package.services.care_packages_service import carePackageService
from src.modules.care_service.services.care_services_service import careServiceService
from src.modules.child.domain.child_domain import Child
from src.modules.child.services.children_service import childService
from src.modules.child_control.services.child_controls_service import childControlService
from src.modules.child_guardian.domain.child_guardian_domain import ChildGuardian
from src.modules.child_guardian.services.child_guardians_service import childGuardianService
from src.modules.guardian.domain.guardian_domain import Guardian
from src.modules.guardian.domain.guardian_errors import GuardianChildNotFoundError, GuardianLinkRateLimitError
from src.modules.guardian.repositories.guardian_repositories import guardianRepository
from src.modules.guardian.services import guardian_register_service
from src.modules.guardian.services.guardian_link_guard_service import MAX_FAILURES_PER_CHILD, identifier_hash
from src.modules.guardian.services.guardians_service import guardianService
from src.modules.guardian_his_child.domain.guardian_his_child_domain import GuardianHisChild
from src.modules.guardian_his_child.repositories.guardian_his_child_repositories import guardianHisChildRepository
from src.modules.guardian_his_child.services import guardian_his_child_sync_service
from src.modules.guardian_his_child.services.guardian_his_children_service import guardianHisChildService
from src.modules.health_facility.services.health_facilities_service import healthFacilityService
from src.modules.his.domain.his_domain import HisChild
from src.modules.his.services.his_service import hisService
from src.modules.portal.domain.portal_errors import PortalAccessError
from src.modules.portal.handlers.portal_overview_handler import portal_overview_handler
from src.modules.portal.repositories.portal_repositories import portalRepository
from src.modules.portal.services import portal_link_child_service, portal_overview_service
from src.modules.user.services.users_service import userService

BIRTH = date(2024, 3, 15)
FACILITY = uuid4()
IP = "203.0.113.5"
PASSWORD = "Clave-Segura-2026!"
NOT_FOUND = guardian_register_service.CHILD_NOT_FOUND_MESSAGE


def sicna_child(padron: str) -> Child:
    return Child(id=uuid4(), padron_code=padron, first_names="Nino", last_names="Prueba", birth_date=BIRTH,
                 health_facility_id=FACILITY)


def his_child(document: str) -> HisChild:
    return HisChild(document_number=document, document_type="DNI", birth_date=BIRTH)


class World:
    """Estado en memoria que imita PostgreSQL (SICNA) y HIS-MINSA."""

    def __init__(self):
        self.guardians: dict[str, Guardian] = {}
        self.sicna: dict[str, Child] = {}
        self.his: dict[str, HisChild] = {}
        self.his_parents: dict[tuple[str, str], str] = {}  # (dni adulto, documento nino) -> parentesco
        self.child_links: dict[tuple, ChildGuardian] = {}
        self.his_links: dict[tuple, GuardianHisChild] = {}
        self.attempts: list[tuple[str, str | None, object, bool]] = []
        self.accounts: list[Guardian] = []
        self.synced: list[dict] = []
        self.discarded: list = []

    def add_guardian(self, dni: str, user_id=None) -> Guardian:
        guardian = Guardian(id=uuid4(), full_name="Padre Registrado", dni=dni, user_id=user_id)
        self.guardians[dni] = guardian
        return guardian


@pytest.fixture
def world(monkeypatch) -> World:
    w = World()

    async def get_by_dni(dni):
        return w.guardians.get(dni)

    async def create_guardian(guardian):
        w.guardians[guardian.dni] = guardian
        return guardian

    async def discard_new(guardian_id):
        w.discarded.append(guardian_id)

    async def approve_pending_link(source, guardian_id, key, verified_by):
        links, k = (w.his_links, (guardian_id, key)) if source == "his" else (w.child_links, (key, guardian_id))
        if source == "sicna":
            k = next((kk for kk in links if str(kk[0]) == key and kk[1] == guardian_id), None)
        link = links.get(k)
        if link is None or link.verified:
            return False
        link.verified, link.verified_by = True, verified_by
        return True

    async def count_link_failures(hashed, ip, user_id):
        failures = [a for a in w.attempts if not a[3]]
        return {
            "identifier": sum(a[0] == hashed for a in failures),
            "ip": sum(ip is not None and a[1] == ip for a in failures),
            "account": sum(user_id is not None and a[2] == user_id for a in failures),
        }

    async def record_link_attempt(hashed, ip, user_id, success):
        w.attempts.append((hashed, ip, user_id, success))

    for name, fn in {
        "get_by_dni": get_by_dni, "create": create_guardian, "discard_new": discard_new,
        "approve_pending_link": approve_pending_link, "count_link_failures": count_link_failures,
        "record_link_attempt": record_link_attempt,
    }.items():
        monkeypatch.setattr(guardianRepository, name, fn)

    async def no_user(username):
        return None

    monkeypatch.setattr(userService, "get_by_username", no_user)

    async def valid_account(*args, **kwargs):
        return None

    monkeypatch.setattr(guardian_register_service, "validate_new_account", valid_account)

    async def create_account(guardian, username, password, temporary=False):
        created = replace(guardian, user_id=uuid4())
        w.guardians[created.dni] = created
        w.accounts.append(created)
        return created

    monkeypatch.setattr(guardian_register_service, "create_account", create_account)

    async def fake_sync(guardian, linked_by=None, trusted=False, requested_by=None):
        w.synced.append({"guardian": guardian, "linked_by": linked_by, "trusted": trusted, "requested_by": requested_by})
        return 0

    monkeypatch.setattr(guardian_register_service, "safe_sync_from_his", fake_sync)
    monkeypatch.setattr(portal_link_child_service, "safe_sync_from_his", fake_sync)

    async def find_sicna(identifier, birth_date):
        child = w.sicna.get(identifier)
        return child if child and child.birth_date == birth_date else None

    async def find_his(identifier, birth_date=None):
        child = w.his.get(identifier)
        return child if child and (birth_date is None or child.birth_date == birth_date) else None

    async def confirm_guardian(dni, document):
        relationship = w.his_parents.get((dni, document))
        return SimpleNamespace(relationship=relationship) if relationship else None

    monkeypatch.setattr(childService, "find_by_identifier", find_sicna)
    monkeypatch.setattr(hisService, "find_child", find_his)
    monkeypatch.setattr(hisService, "confirm_guardian", confirm_guardian)

    async def cg_get_by_id(child_id, guardian_id):
        return w.child_links.get((child_id, guardian_id))

    async def cg_save(link):
        w.child_links[(link.child_id, link.guardian_id)] = link
        return link

    async def his_get_all(guardian_id, document):
        return [l for (g, d), l in w.his_links.items() if g == guardian_id and (document is None or d == document)]

    async def his_save(link):
        key = (link.guardian_id, link.document_number)
        if key in w.his_links:
            return None
        w.his_links[key] = link
        return link

    monkeypatch.setattr(childGuardianService, "get_by_id", cg_get_by_id)
    monkeypatch.setattr(childGuardianService, "save", cg_save)
    monkeypatch.setattr(guardianHisChildService, "get_all", his_get_all)
    monkeypatch.setattr(guardianHisChildService, "save", his_save)
    return w


def link_sicna(w: World, child: Child, guardian: Guardian, verified: bool, relationship="Madre"):
    w.child_links[(child.id, guardian.id)] = ChildGuardian(
        child_id=child.id, guardian_id=guardian.id, relationship=relationship, verified=verified
    )


def link_his(w: World, document: str, guardian: Guardian, verified: bool, relationship="Madre"):
    w.his_links[(guardian.id, document)] = GuardianHisChild(
        guardian_id=guardian.id, document_number=document, birth_date=BIRTH, relationship=relationship, verified=verified
    )


async def register(dni: str, identifier: str, birth_date: date = BIRTH, relationship="Madre"):
    return await guardian_register_service.register(
        dni=dni, full_name="Quien Se Registra", phone=None, email=None, password=PASSWORD,
        child_identifier=identifier, child_birth_date=birth_date, relationship=relationship, ip=IP,
    )


# ---------------------------------------------------------------- P002: toma de cuenta por /auth/register


class TestRegistroSinTomaDeCuenta:
    async def test_padre_existente_con_nino_ajeno_se_rechaza_igual_que_nino_inexistente(self, world):
        victim = world.add_guardian("40000001")
        own, stranger = sicna_child("PAD-0001"), sicna_child("PAD-0002")
        world.sicna = {"PAD-0001": own, "PAD-0002": stranger}
        link_sicna(world, own, victim, verified=True)

        with pytest.raises(GuardianChildNotFoundError) as takeover:
            await register("40000001", "PAD-0002")
        with pytest.raises(GuardianChildNotFoundError) as missing:
            await register("40000001", "PAD-9999")

        assert str(takeover.value) == str(missing.value) == NOT_FOUND  # sin enumeracion
        assert world.accounts == []
        assert world.guardians["40000001"].user_id is None
        assert (stranger.id, victim.id) not in world.child_links  # no se creo vinculo con el nino ajeno
        failed = [a for a in world.attempts if not a[3]]
        assert (identifier_hash("PAD-0002"), IP, None, False) in failed

    async def test_intentos_de_toma_de_cuenta_agotan_el_limite(self, world):
        victim = world.add_guardian("40000002")
        own, stranger = sicna_child("PAD-0011"), sicna_child("PAD-0012")
        world.sicna = {"PAD-0011": own, "PAD-0012": stranger}
        link_sicna(world, own, victim, verified=True)

        for _ in range(MAX_FAILURES_PER_CHILD):
            with pytest.raises(GuardianChildNotFoundError):
                await register("40000002", "PAD-0012")

        with pytest.raises(GuardianLinkRateLimitError):
            await register("40000002", "PAD-0012")
        assert world.accounts == []

    async def test_padre_existente_con_vinculo_solo_pendiente_no_basta(self, world):
        guardian = world.add_guardian("40000003")
        child = sicna_child("PAD-0021")
        world.sicna = {"PAD-0021": child}
        link_sicna(world, child, guardian, verified=False)

        with pytest.raises(GuardianChildNotFoundError, match=NOT_FOUND):
            await register("40000003", "PAD-0021")
        assert world.accounts == []

    async def test_nino_de_his_ajeno_sin_parentesco_en_his_se_rechaza(self, world):
        world.add_guardian("40000004")
        world.his = {"71111111": his_child("71111111")}

        with pytest.raises(GuardianChildNotFoundError, match=NOT_FOUND):
            await register("40000004", "71111111")
        assert world.accounts == []
        assert world.his_links == {}

    async def test_padre_existente_con_su_hijo_verificado_crea_la_cuenta(self, world):
        guardian = world.add_guardian("40000005")
        child = sicna_child("PAD-0031")
        world.sicna = {"PAD-0031": child}
        link_sicna(world, child, guardian, verified=True, relationship="Padre")

        data = await register("40000005", "PAD-0031")

        assert len(world.accounts) == 1 and world.accounts[0].id == guardian.id  # reutiliza el registro del personal
        assert data["child"]["status"] == "verified"
        assert data["child"]["relationship"] == "Padre"
        assert data["child"]["identifier"] == "****0031"
        assert world.synced and world.synced[0]["requested_by"] == world.accounts[0].user_id

    async def test_padre_existente_confirmado_por_his_crea_la_cuenta_verificada(self, world):
        guardian = world.add_guardian("40000006")
        world.his = {"72222222": his_child("72222222")}
        world.his_parents[("40000006", "72222222")] = "Madre"

        data = await register("40000006", "72222222")

        assert data["child"]["status"] == "verified"
        assert world.his_links[(guardian.id, "72222222")].verified is True
        assert len(world.accounts) == 1

    async def test_padre_nuevo_queda_pendiente(self, world):
        world.sicna = {"PAD-0041": sicna_child("PAD-0041")}

        data = await register("40000007", "PAD-0041")

        assert data["child"]["status"] == "pending"
        assert len(world.accounts) == 1
        link = next(iter(world.child_links.values()))
        assert link.verified is False
        assert world.synced == []  # sin vinculo verificado no se sincroniza con HIS


# ---------------------------------------------------------------- P003: estado guardado == estado respondido


@pytest.fixture
def portal_guardian(world, monkeypatch):
    guardian = world.add_guardian("40000100", user_id=uuid4())

    async def by_user(user_id):
        return guardian if user_id == guardian.user_id else None

    monkeypatch.setattr(portalRepository, "get_guardian_by_user", by_user)
    return guardian


async def portal_link(guardian, identifier, relationship="Madre"):
    return await portal_link_child_service.link_child(guardian.user_id, identifier, BIRTH, relationship, IP)


class TestEstadoDelVinculoDesdeElPortal:
    async def test_pendiente_y_his_confirma_queda_verificado(self, world, portal_guardian):
        world.his = {"73333333": his_child("73333333")}
        world.his_parents[("40000100", "73333333")] = "Padre"
        link_his(world, "73333333", portal_guardian, verified=False)

        data = await portal_link(portal_guardian, "73333333")

        stored = world.his_links[(portal_guardian.id, "73333333")]
        assert data["status"] == "verified" and stored.verified is True
        assert stored.verified_by is None  # lo aprobo HIS, no el personal
        assert world.synced[0]["requested_by"] == portal_guardian.user_id

    async def test_ya_verificado_no_responde_pendiente(self, world, portal_guardian):
        child = sicna_child("PAD-0101")
        world.sicna = {"PAD-0101": child}
        link_sicna(world, child, portal_guardian, verified=True)

        data = await portal_link(portal_guardian, "PAD-0101")

        assert data["status"] == "verified"
        assert data["message"] == guardian_register_service.ALREADY_VERIFIED_MESSAGE
        assert world.child_links[(child.id, portal_guardian.id)].verified is True

    async def test_ya_pendiente_sin_confirmacion_sigue_pendiente(self, world, portal_guardian):
        child = sicna_child("PAD-0102")
        world.sicna = {"PAD-0102": child}
        link_sicna(world, child, portal_guardian, verified=False)

        data = await portal_link(portal_guardian, "PAD-0102")

        assert data["status"] == "pending"
        assert world.child_links[(child.id, portal_guardian.id)].verified is False
        assert world.synced == []

    async def test_nuevo_confirmado_por_his_se_guarda_verificado(self, world, portal_guardian):
        world.his = {"74444444": his_child("74444444")}
        world.his_parents[("40000100", "74444444")] = "Madre"

        data = await portal_link(portal_guardian, "74444444")

        stored = world.his_links[(portal_guardian.id, "74444444")]
        assert data["status"] == "verified" and stored.verified is True
        assert stored.linked_by == portal_guardian.user_id

    async def test_nuevo_sin_confirmacion_se_guarda_pendiente(self, world, portal_guardian):
        child = sicna_child("PAD-0103")
        world.sicna = {"PAD-0103": child}

        data = await portal_link(portal_guardian, "PAD-0103")

        assert data["status"] == "pending"
        assert world.child_links[(child.id, portal_guardian.id)].verified is False

    async def test_nino_inexistente_cuenta_como_intento_fallido_de_la_cuenta(self, world, portal_guardian):
        with pytest.raises(GuardianChildNotFoundError):
            await portal_link(portal_guardian, "PAD-0999")
        assert (identifier_hash("PAD-0999"), IP, portal_guardian.user_id, False) in world.attempts


# ---------------------------------------------------------------- P007: linked_by en la auto-vinculacion


class TestLinkedByEnSincronizacionConHis:
    @pytest.fixture
    def his_world(self, monkeypatch):
        state = {"links": {}, "created": [], "approved": []}
        guardian = Guardian(id=uuid4(), full_name="Padre", dni="40000200", user_id=uuid4())

        async def children_of(dni):
            return [SimpleNamespace(document_number=d, birth_date=BIRTH, relationship="Madre") for d in ("75555555", "76666666")]

        async def get_all(guardian_id, document):
            return list(state["links"].values())

        async def create(link):
            state["created"].append(link)
            return link

        async def approve(source, guardian_id, key, verified_by):
            state["approved"].append((source, key, verified_by))
            return True

        async def no_exclusions(guardian_id):
            return set()

        monkeypatch.setattr(hisService, "children_of", children_of)
        monkeypatch.setattr(guardianHisChildRepository, "get_all", get_all)
        monkeypatch.setattr(guardianHisChildRepository, "create", create)
        monkeypatch.setattr(guardianService, "approve_pending_link", approve)
        monkeypatch.setattr(guardian_his_child_sync_service, "get_excluded_documents", no_exclusions)
        state["links"]["75555555"] = GuardianHisChild(guardian_id=guardian.id, document_number="75555555",
                                                      birth_date=BIRTH, verified=True)
        state["links"]["76666666"] = GuardianHisChild(guardian_id=guardian.id, document_number="76666666",
                                                      birth_date=BIRTH, verified=False)
        return guardian, state

    async def test_desde_el_portal_linked_by_es_el_usuario_del_padre(self, his_world):
        guardian, state = his_world
        del state["links"]["76666666"]  # hijo nuevo en HIS

        await guardian_his_child_sync_service.sync_from_his(guardian, requested_by=guardian.user_id)

        assert [link.linked_by for link in state["created"]] == [guardian.user_id]

    async def test_aprobacion_automatica_no_se_atribuye_al_padre(self, his_world):
        guardian, state = his_world

        await guardian_his_child_sync_service.sync_from_his(guardian, requested_by=guardian.user_id)

        assert state["approved"] == [("his", "76666666", None)]

    async def test_el_personal_sigue_quedando_como_linked_by(self, his_world):
        guardian, state = his_world
        del state["links"]["76666666"]
        staff = uuid4()

        await guardian_his_child_sync_service.sync_from_his(guardian, linked_by=staff, requested_by=guardian.user_id)

        assert [link.linked_by for link in state["created"]] == [staff]


# ---------------------------------------------------------------- P006: autorizacion del overview


class TestOverviewSoloHijosPropios:
    @pytest.fixture
    def two_families(self, monkeypatch):
        mine = Guardian(id=uuid4(), full_name="Mio", dni="40000300", user_id=uuid4())
        other = Guardian(id=uuid4(), full_name="Otro", dni="40000301", user_id=uuid4())
        my_child, other_child, my_pending = sicna_child("PAD-0301"), sicna_child("PAD-0302"), sicna_child("PAD-0303")
        his_links = {
            mine.id: [
                GuardianHisChild(guardian_id=mine.id, document_number="77777777", birth_date=BIRTH, verified=True),
                GuardianHisChild(guardian_id=mine.id, document_number="78888888", birth_date=BIRTH, verified=False),
            ],
            other.id: [GuardianHisChild(guardian_id=other.id, document_number="79999999", birth_date=BIRTH, verified=True)],
        }
        followup_calls = []

        async def by_user(user_id):
            return {mine.user_id: mine, other.user_id: other}.get(user_id)

        async def verified_children(guardian_id):
            return {mine.id: [(my_child, "Madre")], other.id: [(other_child, "Padre")]}.get(guardian_id, [])

        async def pending_children(guardian_id):
            return {mine.id: [(my_pending, "Madre", None)]}.get(guardian_id, [])

        async def his_get_all(guardian_id, document):
            return his_links.get(guardian_id, [])

        async def followup(links):
            followup_calls.append(links)
            return {"children": [{"source": "his", "document_number": l["document_number"]} for l in links], "controls": []}

        async def empty(*args, **kwargs):
            return []

        async def no_sync(*args, **kwargs):
            return 0

        monkeypatch.setattr(portalRepository, "get_guardian_by_user", by_user)
        monkeypatch.setattr(portalRepository, "get_children_of_guardian", verified_children)
        monkeypatch.setattr(portalRepository, "get_pending_children_of_guardian", pending_children)
        monkeypatch.setattr(guardianHisChildService, "get_all", his_get_all)
        monkeypatch.setattr(hisService, "followup", followup)
        monkeypatch.setattr(childControlService, "get_all", empty)
        monkeypatch.setattr(healthFacilityService, "get_all", empty)
        monkeypatch.setattr(carePackageService, "get_all", empty)
        monkeypatch.setattr(careServiceService, "get_all", empty)
        monkeypatch.setattr(portal_overview_service, "safe_sync_from_his", no_sync)
        monkeypatch.setattr(portal_overview_service, "_last_sync", {})
        return SimpleNamespace(mine=mine, my_child=my_child, other_child=other_child, followup_calls=followup_calls)

    async def test_solo_ve_sus_hijos_verificados(self, two_families):
        data = await portal_overview_service.overview(two_families.mine.user_id)

        sicna_ids = {c["id"] for c in data["children"] if c["source"] == "sicna"}
        his_docs = {c["document_number"] for c in data["children"] if c["source"] == "his"}
        assert sicna_ids == {str(two_families.my_child.id)}
        assert str(two_families.other_child.id) not in sicna_ids
        assert his_docs == {"77777777"}  # ni el pendiente propio ni el hijo HIS del otro padre
        assert data["guardian"]["id"] == str(two_families.mine.id)

    async def test_pendientes_solo_enmascarados(self, two_families):
        data = await portal_overview_service.overview(two_families.mine.user_id)

        identifiers = {p["identifier"] for p in data["pending_links"]}
        assert identifiers == {"****8888", "****0303"}
        assert all(set(p) == {"source", "identifier", "relationship", "requested_at"} for p in data["pending_links"])

    async def test_usuario_sin_padre_recibe_403(self, two_families):
        with pytest.raises(PortalAccessError):
            await portal_overview_service.overview(uuid4())

        request = SimpleNamespace(state=SimpleNamespace(user={"sub": str(uuid4())}))
        response = await portal_overview_handler(request)
        assert response.status_code == 403

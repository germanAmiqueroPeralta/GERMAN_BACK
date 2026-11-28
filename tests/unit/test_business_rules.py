"""Reglas de negocio de los modulos de ninos, paquetes, prestaciones, controles CRED y reclamos.

Los servicios que consultan la BD se reemplazan por dobles de prueba (monkeypatch); asi se
valida solo la regla, sin PostgreSQL.
"""

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.care_package.domain.care_package_domain import CarePackage
from src.modules.care_package.domain.care_package_errors import CarePackageValidationError
from src.modules.care_package.services.care_package_validate_service import validate_care_package
from src.modules.care_package.services.care_packages_service import carePackageService
from src.modules.care_service.domain.care_service_domain import CareService
from src.modules.care_service.domain.care_service_errors import CareServiceValidationError
from src.modules.care_service.services.care_service_validate_service import validate_care_service
from src.modules.care_service.services.care_services_service import careServiceService
from src.modules.child.domain.child_domain import Child
from src.modules.child.domain.child_errors import ChildValidationError
from src.modules.child.services.child_validate_service import validate_child, validate_health_facility
from src.modules.child.services.children_service import childService
from src.modules.child_control.domain.child_control_domain import ChildControl
from src.modules.child_control.domain.child_control_errors import ChildControlValidationError
from src.modules.child_control.services.child_control_validate_service import validate_child_control
from src.modules.claim.domain.claim_domain import Claim
from src.modules.claim.domain.claim_errors import ClaimValidationError
from src.modules.claim.services.claim_validate_service import validate_claim
from src.modules.health_facility.services.health_facilities_service import healthFacilityService

TODAY = date.today()


def fake_lookup(monkeypatch, service, items: dict):
    """Reemplaza service.get_by_id por una busqueda en un diccionario en memoria."""

    async def get_by_id(item_id):
        return items.get(item_id)

    monkeypatch.setattr(service, "get_by_id", get_by_id)


def make_child(**kw) -> Child:
    base = dict(
        id=uuid4(), padron_code="P-001", first_names="Ana", last_names="Quispe",
        birth_date=TODAY - timedelta(days=60), health_facility_id=uuid4(),
    )
    return Child(**{**base, **kw})


def make_package(**kw) -> CarePackage:
    base = dict(id=uuid4(), code="CRED", name="CRED", min_age_days=0, max_age_days=365)
    return CarePackage(**{**base, **kw})


def make_service(**kw) -> CareService:
    base = dict(id=uuid4(), package_id=uuid4(), code="CRED1", name="Control 1", min_age_days=0, max_age_days=30)
    return CareService(**{**base, **kw})


# ---------- Nino ----------

class TestChild:
    def test_fecha_de_nacimiento_futura_es_invalida(self):
        with pytest.raises(ChildValidationError, match="futura"):
            validate_child(make_child(birth_date=TODAY + timedelta(days=1)))

    def test_fecha_de_nacimiento_hoy_es_valida(self):
        validate_child(make_child(birth_date=TODAY))

    async def test_establecimiento_inexistente(self, monkeypatch):
        fake_lookup(monkeypatch, healthFacilityService, {})
        with pytest.raises(ChildValidationError, match="no existe"):
            await validate_health_facility(uuid4())

    async def test_establecimiento_inactivo(self, monkeypatch):
        facility_id = uuid4()
        fake_lookup(monkeypatch, healthFacilityService, {facility_id: SimpleNamespace(active=False)})
        with pytest.raises(ChildValidationError, match="inactivo"):
            await validate_health_facility(facility_id)

    async def test_establecimiento_activo(self, monkeypatch):
        facility_id = uuid4()
        fake_lookup(monkeypatch, healthFacilityService, {facility_id: SimpleNamespace(active=True)})
        await validate_health_facility(facility_id)


# ---------- Paquete y prestacion ----------

class TestCarePackageAndService:
    def test_paquete_con_rango_de_edad_invertido(self):
        with pytest.raises(CarePackageValidationError):
            validate_care_package(make_package(min_age_days=100, max_age_days=10))

    def test_paquete_con_rango_de_un_dia_es_valido(self):
        validate_care_package(make_package(min_age_days=10, max_age_days=10))

    async def test_prestacion_con_rango_invertido(self):
        with pytest.raises(CareServiceValidationError):
            await validate_care_service(make_service(min_age_days=31, max_age_days=30), check_package=False)

    async def test_prestacion_con_paquete_inexistente(self, monkeypatch):
        fake_lookup(monkeypatch, carePackageService, {})
        with pytest.raises(CareServiceValidationError, match="no existe"):
            await validate_care_service(make_service(), check_package=True)

    async def test_prestacion_con_paquete_inactivo(self, monkeypatch):
        package = make_package(active=False)
        fake_lookup(monkeypatch, carePackageService, {package.id: package})
        with pytest.raises(CareServiceValidationError, match="inactivo"):
            await validate_care_service(make_service(package_id=package.id), check_package=True)

    async def test_prestacion_con_paquete_activo(self, monkeypatch):
        package = make_package()
        fake_lookup(monkeypatch, carePackageService, {package.id: package})
        await validate_care_service(make_service(package_id=package.id), check_package=True)


# ---------- Control CRED ----------

class TestChildControl:
    @pytest.fixture
    def world(self, monkeypatch):
        child = make_child()
        package = make_package()
        service = make_service(package_id=package.id)
        fake_lookup(monkeypatch, childService, {child.id: child})
        fake_lookup(monkeypatch, carePackageService, {package.id: package})
        fake_lookup(monkeypatch, careServiceService, {service.id: service})
        fake_lookup(monkeypatch, healthFacilityService, {})
        return SimpleNamespace(child=child, package=package, service=service)

    @staticmethod
    def control(world, **kw) -> ChildControl:
        return ChildControl(**{**dict(id=uuid4(), child_id=world.child.id, service_id=world.service.id), **kw})

    async def test_control_pendiente_valido(self, world):
        await validate_child_control(self.control(world), is_new=True, facility_changed=False)

    async def test_completed_exige_fecha(self, world):
        with pytest.raises(ChildControlValidationError, match="completed_date"):
            await validate_child_control(self.control(world, status="completed"), True, False)

    async def test_solo_completed_puede_tener_fecha(self, world):
        with pytest.raises(ChildControlValidationError):
            await validate_child_control(self.control(world, completed_date=TODAY), True, False)

    async def test_completed_valido(self, world):
        await validate_child_control(self.control(world, status="completed", completed_date=TODAY), True, False)

    async def test_completed_date_no_puede_ser_antes_de_nacer(self, world):
        control = self.control(world, status="completed", completed_date=world.child.birth_date - timedelta(days=1))
        with pytest.raises(ChildControlValidationError, match="entre la fecha de nacimiento y hoy"):
            await validate_child_control(control, True, False)

    async def test_completed_date_no_puede_ser_futura(self, world):
        control = self.control(world, status="completed", completed_date=TODAY + timedelta(days=1))
        with pytest.raises(ChildControlValidationError):
            await validate_child_control(control, True, False)

    async def test_scheduled_date_antes_de_nacer(self, world):
        control = self.control(world, scheduled_date=world.child.birth_date - timedelta(days=1))
        with pytest.raises(ChildControlValidationError, match="scheduled_date"):
            await validate_child_control(control, True, False)

    async def test_nino_inexistente(self, world):
        with pytest.raises(ChildControlValidationError, match="child_id"):
            await validate_child_control(self.control(world, child_id=uuid4()), True, False)

    async def test_nino_inactivo_no_admite_controles_nuevos(self, world):
        world.child.active = False
        with pytest.raises(ChildControlValidationError, match="inactivo"):
            await validate_child_control(self.control(world), True, False)

    async def test_nino_inactivo_si_permite_editar_controles(self, world):
        world.child.active = False
        await validate_child_control(self.control(world), is_new=False, facility_changed=False)

    async def test_prestacion_inexistente(self, world):
        with pytest.raises(ChildControlValidationError, match="service_id"):
            await validate_child_control(self.control(world, service_id=uuid4()), True, False)

    async def test_prestacion_inactiva(self, world):
        world.service.active = False
        with pytest.raises(ChildControlValidationError, match="prestacion indicada esta inactiva"):
            await validate_child_control(self.control(world), True, False)

    async def test_paquete_de_riesgo_rechaza_nino_sin_riesgo(self, world):
        world.package.at_risk_newborn_only = True
        with pytest.raises(ChildControlValidationError, match="recien nacidos en riesgo"):
            await validate_child_control(self.control(world), True, False)

    async def test_paquete_de_riesgo_acepta_prematuro(self, world):
        world.package.at_risk_newborn_only = True
        world.child.birth_condition = "premature"
        await validate_child_control(self.control(world), True, False)

    async def test_establecimiento_inexistente(self, world):
        control = self.control(world, health_facility_id=uuid4())
        with pytest.raises(ChildControlValidationError, match="health_facility_id"):
            await validate_child_control(control, True, facility_changed=True)


# ---------- Reclamo ----------

class TestClaim:
    @staticmethod
    def claim(**kw) -> Claim:
        base = dict(
            id=uuid4(), child_id=uuid4(), requester_user_id=uuid4(), requester_dni="45678912",
            child_identifier="P-001", message="No registraron la vacuna",
        )
        return Claim(**{**base, **kw})

    async def test_reclamo_valido(self):
        await validate_claim(self.claim(), None)

    async def test_fecha_de_atencion_futura(self):
        with pytest.raises(ClaimValidationError, match="futura"):
            await validate_claim(self.claim(attention_date=TODAY + timedelta(days=1)), None)

    @pytest.mark.parametrize("status", ["resolved", "rejected"])
    async def test_resolver_o_rechazar_exige_respuesta(self, status):
        with pytest.raises(ClaimValidationError, match="response"):
            await validate_claim(self.claim(status=status), None)

    async def test_resolver_con_respuesta(self):
        await validate_claim(self.claim(status="resolved", response="Se corrigio el registro"), None)

    async def test_prestacion_inexistente(self, monkeypatch):
        fake_lookup(monkeypatch, careServiceService, {})
        with pytest.raises(ClaimValidationError, match="service_id"):
            await validate_claim(self.claim(service_id=uuid4()), None)

    async def test_no_revalida_la_prestacion_si_no_cambio(self, monkeypatch):
        fake_lookup(monkeypatch, careServiceService, {})
        claim = self.claim(service_id=uuid4())
        await validate_claim(claim, current=claim)

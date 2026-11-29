"""Reglas CRED calculadas a partir de HIS-MINSA: condicion al nacer, asignacion de atenciones a
prestaciones, nivel de cobertura y normalizacion de nombres de establecimientos."""

from datetime import date, timedelta
from uuid import uuid4

import pytest

from src.modules.care_package.domain.care_package_domain import CarePackage
from src.modules.care_service.domain.care_service_domain import CareService
from src.modules.his.domain.his_domain import (
    EARLY_TOLERANCE_DAYS,
    HisAttention,
    HisRule,
    birth_condition,
    csv_cell,
    measure,
    relationship_label,
)
from src.modules.his.services import his_population_service
from src.modules.his.services.his_coverage_service import level_of
from src.modules.his.services.his_followup_service import assign_services, index_rules
from src.modules.his.services.his_territory_service import core_name, normalize, pretty

BIRTH = date(2026, 1, 1)


def attention(code: str, days_after_birth: int, dose_id=None, lab_value=None) -> HisAttention:
    return HisAttention(
        patient_id="P1", attention_date=BIRTH + timedelta(days=days_after_birth), code=code,
        description=None, dose_id=dose_id, dose=None, lab_value=lab_value, batch=None, page=None,
        record=None, weight=None, height=None, hemoglobin=None, facility_name="PS Prueba",
    )


# ---------- Condicion al nacer ----------

@pytest.mark.parametrize(
    "codes, expected",
    [
        ([], "none"),
        (["Z001"], "none"),
        (["P0700"], "low_weight"),
        (["p072"], "premature"),
        (["P071", "P073"], "premature_low_weight"),
    ],
)
def test_birth_condition(codes, expected):
    assert birth_condition([attention(c, 0) for c in codes]) == expected


# ---------- Nivel de cobertura (semaforo) ----------

@pytest.mark.parametrize(
    "done, due, expected",
    [
        (0, 0, (0, "pending")),
        (8, 10, (80, "ok")),
        (10, 10, (100, "ok")),
        (79, 100, (79, "late")),
        (1, 2, (50, "late")),
        (49, 100, (49, "critical")),
        (0, 5, (0, "critical")),
        (2, 3, (67, "late")),  # redondeo igual que Math.round del front
    ],
)
def test_level_of(done, due, expected):
    assert level_of(done, due) == expected


# ---------- Asignacion de atenciones HIS a prestaciones del catalogo ----------

class TestAssignServices:
    def setup_method(self):
        self.package = CarePackage(id=uuid4(), code="CRED", name="CRED", min_age_days=0, max_age_days=365)
        self.service = CareService(
            id=uuid4(), package_id=self.package.id, code="CRED1", name="Control 1", min_age_days=28, max_age_days=60,
        )
        self.rules = index_rules([HisRule(his_code="z001", service_id=self.service.id)])

    def assign(self, attentions, condition="none"):
        return assign_services(
            BIRTH, attentions, self.rules,
            {self.service.id: self.service}, {self.package.id: self.package}, condition,
        )

    def test_atencion_dentro_del_rango_cumple_la_prestacion(self):
        result = self.assign([attention("Z001", 30)])
        assert list(result) == [self.service.id]

    def test_codigo_sin_regla_no_cumple(self):
        assert self.assign([attention("Z999", 30)]) == {}

    def test_tolerancia_de_adelanto(self):
        assert self.assign([attention("Z001", 28 - EARLY_TOLERANCE_DAYS)]) != {}
        assert self.assign([attention("Z001", 28 - EARLY_TOLERANCE_DAYS - 1)]) == {}

    def test_fuera_de_la_edad_maxima_no_cumple(self):
        assert self.assign([attention("Z001", 61)]) == {}

    def test_la_primera_atencion_valida_es_la_que_cuenta(self):
        first, second = attention("Z001", 30), attention("Z001", 40)
        assert self.assign([first, second])[self.service.id] is first

    def test_prestacion_inactiva_no_se_asigna(self):
        self.service.active = False
        assert self.assign([attention("Z001", 30)]) == {}

    def test_paquete_de_riesgo_solo_para_ninos_en_riesgo(self):
        self.package.at_risk_newborn_only = True
        assert self.assign([attention("Z001", 30)], condition="none") == {}
        assert self.assign([attention("Z001", 30)], condition="premature") != {}

    def test_regla_con_dosis_exige_la_misma_dosis(self):
        self.rules = index_rules([HisRule(his_code="90670", service_id=self.service.id, dose_id=2)])
        assert self.assign([attention("90670", 30, dose_id=1)]) == {}
        assert self.assign([attention("90670", 30, dose_id=2)]) != {}

    def test_regla_con_valor_de_laboratorio(self):
        self.rules = index_rules([HisRule(his_code="Z001", service_id=self.service.id, lab_value="tsa")])
        assert self.assign([attention("Z001", 30, lab_value="TA")]) == {}
        assert self.assign([attention("Z001", 30, lab_value="TSA")]) != {}


# ---------- Utilidades de datos HIS ----------

@pytest.mark.parametrize("value, expected", [(None, None), (0, None), ("3.50", "3.5"), (12, "12")])
def test_measure(value, expected):
    assert measure(value) == expected


@pytest.mark.parametrize(
    "his, expected", [("MADRE", "Madre"), (" abuela ", "Abuelo(a)"), ("VECINO", "Apoderado"), (None, "Apoderado")]
)
def test_relationship_label(his, expected):
    assert relationship_label(his) == expected


def test_normalize_quita_tildes_y_signos():
    assert normalize("  Ñahuinpuquio-Bajo  (Ayacucho) ") == "NAHUINPUQUIO BAJO AYACUCHO"


def test_pretty():
    assert pretty("CENTRO DE SALUD SAN JUAN DE LA FRONTERA") == "Centro de Salud San Juan de la Frontera"


def test_core_name_quita_sufijo_entre_parentesis():
    assert core_name("Santa Elena (Huamanga)") == "SANTA ELENA"


# ---------- Exportacion CSV: neutralizacion de formulas (Principio VI, OWASP CSV Injection) ----------

class TestCsvCell:
    @pytest.mark.parametrize("value", ["=HYPERLINK(\"http://x\")", "+1+1", "-2+3", "@SUM(A1)", "\tdato", "\rdato"])
    def test_neutraliza_textos_que_empiezan_como_formula(self, value):
        assert csv_cell(value) == f"'{value}"

    @pytest.mark.parametrize("value", ["Ana", "", "2026-01-01", "a=b", " =1"])
    def test_no_toca_textos_normales(self, value):
        assert csv_cell(value) == value

    @pytest.mark.parametrize("value", [-5, 0, 12.5, None])
    def test_no_toca_numeros_ni_vacios(self, value):
        assert csv_cell(value) == value


async def test_export_children_neutraliza_las_celdas(monkeypatch):
    row = {
        "document_type": "DNI", "document_number": "12345678", "first_names": "=cmd|' /C calc'!A0",
        "last_names": "@Perez", "birth_date": "2026-01-01", "gender": "M", "facility_name": "+PS",
        "micro_red": "-MR", "coverage": {"attentions": 3, "value": -1, "level": "ok"},
        "his_guardians": [], "linked": [{"relationship": "=Madre", "full_name": "Rosa"}],
    }

    async def list_children(query, page, size, scope):
        return {"children": [row]}

    monkeypatch.setattr(his_population_service, "list_children", list_children)
    data = await his_population_service.export_children(his_population_service.ListQuery())
    line = data["content"].splitlines()[1]
    assert data["rows"] == 1
    assert "'=cmd|" in line and ";'@Perez;" in line and ";'+PS;" in line and ";'-MR;" in line
    assert "'=Madre: Rosa" in line
    assert ";3;" in line and ";-1;" in line  # los numeros no se tocan

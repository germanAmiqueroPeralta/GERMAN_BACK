"""Maquina de estados del reclamo e inmutabilidad del mensaje del padre (spec 005, FR-011/FR-012).

Tabla elegida: pending -> in_review | resolved | rejected; in_review -> resolved | rejected;
resolved y rejected son finales. Se prueban todas las combinaciones de los 4 estados.
"""

from dataclasses import replace
from itertools import product
from pathlib import Path
from uuid import uuid4

import pytest

from src.modules.claim.domain.claim_domain import (
    CLAIM_TRANSITIONS,
    CLOSED_STATUSES,
    Claim,
    can_transition,
    next_statuses,
)
from src.modules.claim.domain.claim_errors import ClaimValidationError
from src.modules.claim.services.claim_validate_service import validate_claim

STATUSES = ["pending", "in_review", "resolved", "rejected"]

ALLOWED = {
    ("pending", "in_review"),
    ("pending", "resolved"),
    ("pending", "rejected"),
    ("in_review", "resolved"),
    ("in_review", "rejected"),
}
CHANGES = [(a, b) for a, b in product(STATUSES, STATUSES) if a != b]
FORBIDDEN = [pair for pair in CHANGES if pair not in ALLOWED]

MIGRATION = Path(__file__).resolve().parents[2] / "src" / "core" / "db" / "sql" / "migrations" / "015_claim_transitions.sql"


def claim(**kw) -> Claim:
    base = dict(
        id=uuid4(), child_id=uuid4(), requester_user_id=uuid4(), requester_dni="45678912",
        child_identifier="P-001", message="No registraron la vacuna",
    )
    return Claim(**{**base, **kw})


def with_response(status: str) -> str | None:
    return "Respuesta del establecimiento" if status in CLOSED_STATUSES else None


# ---------- Tabla de transiciones (dominio) ----------

def test_la_tabla_cubre_todos_los_estados():
    assert set(CLAIM_TRANSITIONS) == set(STATUSES)
    assert CLOSED_STATUSES == {"resolved", "rejected"}


def test_los_estados_cerrados_son_finales():
    for status in CLOSED_STATUSES:
        assert next_statuses(status) == frozenset()


@pytest.mark.parametrize("current, target", sorted(ALLOWED))
def test_transicion_permitida_en_el_dominio(current, target):
    assert can_transition(current, target)


@pytest.mark.parametrize("current, target", FORBIDDEN)
def test_transicion_prohibida_en_el_dominio(current, target):
    assert not can_transition(current, target)


@pytest.mark.parametrize("status", STATUSES)
def test_quedarse_en_el_mismo_estado_es_valido(status):
    assert can_transition(status, status)


def test_estado_desconocido_no_tiene_siguientes():
    assert next_statuses("archived") == frozenset()


# ---------- Validacion de la revision (servicio) ----------

@pytest.mark.parametrize("current, target", sorted(ALLOWED))
async def test_revision_con_transicion_permitida(current, target):
    before = claim(status=current, response=with_response(current))
    await validate_claim(replace(before, status=target, response=with_response(target) or before.response), before)


@pytest.mark.parametrize("current, target", FORBIDDEN)
async def test_revision_con_transicion_prohibida(current, target):
    before = claim(status=current, response=with_response(current))
    after = replace(before, status=target, response=with_response(target) or "Reabierto")
    with pytest.raises(ClaimValidationError, match="no se puede|No se puede"):
        await validate_claim(after, before)


@pytest.mark.parametrize("status", ["resolved", "rejected"])
async def test_reclamo_cerrado_no_se_reabre_y_lo_dice(status):
    before = claim(status=status, response="Listo")
    with pytest.raises(ClaimValidationError, match="no se puede reabrir"):
        await validate_claim(replace(before, status="pending"), before)


async def test_in_review_no_vuelve_a_pending():
    before = claim(status="in_review")
    with pytest.raises(ClaimValidationError, match="En revision a Pendiente"):
        await validate_claim(replace(before, status="pending"), before)


@pytest.mark.parametrize("status", ["resolved", "rejected"])
async def test_respuesta_de_reclamo_cerrado_no_se_modifica(status):
    before = claim(status=status, response="Listo")
    with pytest.raises(ClaimValidationError, match="respuesta de un reclamo cerrado"):
        await validate_claim(replace(before, response="Otra respuesta"), before)


async def test_reclamo_cerrado_admite_editar_otros_datos():
    before = claim(status="resolved", response="Listo")
    await validate_claim(replace(before, attention_date=None, service_id=None), before)


@pytest.mark.parametrize("status", ["pending", "in_review"])
async def test_reclamo_abierto_admite_cambiar_la_respuesta(status):
    before = claim(status=status)
    await validate_claim(replace(before, response="Estamos verificando"), before)


@pytest.mark.parametrize("target", ["resolved", "rejected"])
@pytest.mark.parametrize("response", [None, "", "   "])
async def test_cerrar_sin_respuesta_sigue_prohibido(target, response):
    before = claim(status="in_review")
    with pytest.raises(ClaimValidationError, match="debe enviar response"):
        await validate_claim(replace(before, status=target, response=response), before)


# ---------- Mensaje del padre inmutable ----------

@pytest.mark.parametrize("status", STATUSES)
async def test_el_personal_no_cambia_el_mensaje(status):
    before = claim(status=status, response=with_response(status))
    with pytest.raises(ClaimValidationError, match="mensaje del reclamo"):
        await validate_claim(replace(before, message="Texto cambiado por el personal"), before)


async def test_mismo_mensaje_no_es_un_cambio():
    before = claim()
    await validate_claim(replace(before, message=str(before.message), status="in_review"), before)


async def test_al_crear_no_se_valida_la_transicion():
    # Sin `current` (creacion) solo aplican las reglas generales.
    await validate_claim(claim(), None)


# ---------- Guarda en la BD (migracion 015) ----------

def test_la_migracion_015_refuerza_las_reglas_en_postgresql():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("--") and "BEGIN;" in sql and sql.rstrip().endswith("COMMIT;")
    assert "CREATE OR REPLACE FUNCTION check_claim_update()" in sql
    assert "DROP TRIGGER IF EXISTS trg_claims_transition ON claims;" in sql
    assert "BEFORE UPDATE ON claims" in sql
    for name in ("claims_message_immutable", "claims_closed_response", "claims_status_transition", "claims_response_required"):
        assert f"CONSTRAINT = '{name}'" in sql
    # Las transiciones de la BD son las mismas del dominio.
    assert "OLD.status = 'pending' AND NEW.status IN ('in_review', 'resolved', 'rejected')" in sql
    assert "OLD.status = 'in_review' AND NEW.status IN ('resolved', 'rejected')" in sql
    assert next_statuses("pending") == {"in_review", "resolved", "rejected"}
    assert next_statuses("in_review") == {"resolved", "rejected"}


def test_el_repositorio_no_actualiza_el_mensaje():
    repo = Path(__file__).resolve().parents[2] / "src" / "modules" / "claim" / "repositories" / "claim_update_repository.py"
    set_clause = repo.read_text(encoding="utf-8").split("SET", 1)[1].split("WHERE", 1)[0]
    assert "message" not in set_clause

"""Regla de negocio: politica de contrasenas (ASVS V6.2)."""

import pytest

from src.core.security.password_policy import (
    MAX_LENGTH,
    MIN_LENGTH,
    PasswordPolicyError,
    ensure_strong_password,
    password_problems,
)


def test_acepta_contrasena_robusta():
    assert password_problems("Tr1g0-Verde-Montana", "jperez", "45678912") == []


@pytest.mark.parametrize("password", [None, "", "Ab1!", "x" * (MIN_LENGTH - 1)])
def test_rechaza_contrasenas_cortas(password):
    problems = password_problems(password)
    assert problems == [f"La contrasena debe tener al menos {MIN_LENGTH} caracteres"]


def test_rechaza_contrasenas_demasiado_largas():
    problems = password_problems("Kq7" + "z" * MAX_LENGTH)
    assert any("no debe superar" in p for p in problems)


@pytest.mark.parametrize("password", ["password", "12345678", "password!"])
def test_rechaza_contrasenas_comunes(password):
    assert any("demasiado comun" in p for p in password_problems(password))


@pytest.mark.parametrize(
    "password, username, dni",
    [
        ("mi-jperez-2026", "jperez", None),
        ("clave45678912", "otro", "45678912"),
        ("SicnaSegura2026", None, None),
    ],
)
def test_rechaza_contrasenas_con_datos_personales_o_del_sistema(password, username, dni):
    assert any("no puede contener" in p for p in password_problems(password, username, dni))


def test_usa_la_parte_local_del_correo():
    problems = password_problems("hola-mariaflores-99", "otro", None, "mariaflores@salud.gob.pe")
    assert any("no puede contener" in p for p in problems)


def test_ensure_strong_password_lanza_error():
    with pytest.raises(PasswordPolicyError):
        ensure_strong_password("123")
    ensure_strong_password("Tr1g0-Verde-Montana")

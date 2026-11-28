"""Seguridad: hash de contrasenas, JWT, TOTP (MFA) y cifrado de secretos."""

import jwt as pyjwt
import pytest

from src.core.security import totp
from src.core.security.jwt import (
    create_access_token,
    create_mfa_token,
    decode_access_token,
    decode_mfa_token,
)
from src.core.security.password import generate_password, hash_password, needs_rehash, verify_password
from src.core.security.secret_box import open_sealed, seal


class TestPassword:
    def test_hash_y_verificacion(self):
        hashed = hash_password("Tr1g0-Verde-Montana")
        assert hashed != "Tr1g0-Verde-Montana"
        assert verify_password("Tr1g0-Verde-Montana", hashed)
        assert not verify_password("otra-clave", hashed)

    def test_hash_invalido_no_revienta(self):
        assert verify_password("x", "no-es-un-hash") is False
        assert needs_rehash("no-es-un-hash") is True

    def test_generate_password_tiene_letras_y_digitos(self):
        for _ in range(20):
            value = generate_password()
            assert len(value) == 16
            assert any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


class TestJwt:
    def test_access_token_ida_y_vuelta(self):
        token = create_access_token({"sub": "user-1", "sid": "session-1"})
        payload = decode_access_token(token)
        assert payload["sub"] == "user-1" and payload["sid"] == "session-1"

    def test_access_token_exige_sid(self):
        token = create_access_token({"sub": "user-1"})
        with pytest.raises(pyjwt.PyJWTError):
            decode_access_token(token)

    def test_token_mfa_no_sirve_como_access_token(self):
        mfa = create_mfa_token("user-1")
        assert decode_mfa_token(mfa)["sub"] == "user-1"
        with pytest.raises(pyjwt.PyJWTError):
            decode_access_token(mfa)

    def test_token_alterado_es_rechazado(self):
        token = create_access_token({"sub": "user-1", "sid": "s"})
        with pytest.raises(pyjwt.PyJWTError):
            decode_access_token(token[:-2] + ("AA" if not token.endswith("AA") else "BB"))


class TestTotp:
    SECRET = "JBSWY3DPEHPK3PXP"

    def test_codigo_actual_es_valido(self):
        now = 1_700_000_000
        code = totp.code_at(self.SECRET, totp.current_step(now))
        assert totp.verify(self.SECRET, code, now=now) == totp.current_step(now)

    def test_tolera_un_paso_de_desfase(self):
        now = 1_700_000_000
        previous = totp.code_at(self.SECRET, totp.current_step(now) - 1)
        assert totp.verify(self.SECRET, previous, now=now) is not None

    def test_no_permite_reutilizar_un_codigo(self):
        now = 1_700_000_000
        step = totp.current_step(now)
        code = totp.code_at(self.SECRET, step)
        assert totp.verify(self.SECRET, code, last_step=step, now=now) is None

    @pytest.mark.parametrize("code", ["", "12345", "abcdef", "1234567"])
    def test_formato_invalido(self, code):
        assert totp.verify(self.SECRET, code) is None

    def test_codigos_de_recuperacion(self):
        codes = totp.new_recovery_codes()
        assert len(codes) == 8 and len(set(codes)) == 8
        assert totp.hash_recovery_code(codes[0].lower()) == totp.hash_recovery_code(codes[0])


class TestSecretBox:
    KEY = b"k" * 32

    def test_cifra_y_descifra(self):
        token = seal(self.KEY, "secreto-totp", "mfa:user-1")
        assert token.startswith("v1:") and "secreto-totp" not in token
        assert open_sealed(self.KEY, token, "mfa:user-1") == "secreto-totp"

    def test_contexto_distinto_falla(self):
        token = seal(self.KEY, "secreto", "mfa:user-1")
        with pytest.raises(ValueError):
            open_sealed(self.KEY, token, "mfa:user-2")

    def test_clave_distinta_falla(self):
        token = seal(self.KEY, "secreto", "ctx")
        with pytest.raises(ValueError):
            open_sealed(b"x" * 32, token, "ctx")

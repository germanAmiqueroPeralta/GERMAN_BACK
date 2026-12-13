"""Varios servidores detras del ALB: estado compartido en Redis (limites, cache de lectura) y
evidencias en S3. Se usan dobles en memoria de Redis y de S3 (sin red)."""

import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.core.cache import shared_cache
from src.core.security import throttle as throttle_mod
from src.core.storage import file_storage
from src.modules.auth.handlers import login_rate_limiter as limiter
from src.modules.his.repositories import his_guardians_repository as guardians_repo
from src.modules.permission.repositories.permission_repositories import permissionRepository
from src.modules.permission.services import permission_user_has_service as perms


class FakeRedis:
    """Lo minimo de redis.asyncio que usa shared_cache, con vencimientos reales."""

    def __init__(self):
        self.data: dict[str, tuple[str, float | None]] = {}
        self.fail = False
        self.calls = 0

    def _alive(self, key):
        entry = self.data.get(key)
        if entry and entry[1] is not None and entry[1] <= time.monotonic():
            del self.data[key]
            return None
        return entry

    def _guard(self):
        self.calls += 1
        if self.fail:
            raise ConnectionError("redis caido")

    async def get(self, key):
        self._guard()
        entry = self._alive(key)
        return entry[0] if entry else None

    async def set(self, key, value, ex=None):
        self._guard()
        self.data[key] = (value, time.monotonic() + ex if ex else None)

    async def delete(self, *keys):
        self._guard()
        for k in keys:
            self.data.pop(k, None)

    async def incr(self, key):
        self._guard()
        entry = self._alive(key)
        value = int(entry[0]) + 1 if entry else 1
        self.data[key] = (str(value), entry[1] if entry else None)
        return value

    async def expire(self, key, seconds, nx=False):
        self._guard()
        entry = self._alive(key)
        if entry and not (nx and entry[1] is not None):
            self.data[key] = (entry[0], time.monotonic() + seconds)
        return True

    async def ping(self):
        self._guard()
        return True

    async def aclose(self):
        pass

    def pipeline(self, transaction=True):
        redis = self

        class Pipe:
            def __init__(self):
                self.ops = []

            def incr(self, key):
                self.ops.append(("incr", (key,), {}))

            def expire(self, key, seconds, nx=False):
                self.ops.append(("expire", (key, seconds), {"nx": nx}))

            async def execute(self):
                return [await getattr(redis, name)(*args, **kwargs) for name, args, kwargs in self.ops]

        return Pipe()


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(shared_cache.config, "redis_url", "rediss://:clave@redis.interno:6379/0")
    monkeypatch.setattr(shared_cache, "_client", fake)
    monkeypatch.setattr(shared_cache, "_down_until", 0.0)
    limiter._attempts.clear()
    limiter._unknown_logins.clear()
    throttle_mod._hits.clear()
    perms._cache.clear()
    guardians_repo._tables_cache.clear()
    yield fake
    limiter._attempts.clear()
    limiter._unknown_logins.clear()
    throttle_mod._hits.clear()
    perms._cache.clear()
    guardians_repo._tables_cache.clear()


def otro_servidor():
    """Simula otro servidor: la memoria local de cada proceso arranca vacia; Redis es el mismo."""
    limiter._attempts.clear()
    limiter._unknown_logins.clear()
    throttle_mod._hits.clear()
    perms._cache.clear()
    guardians_repo._tables_cache.clear()


# ---------- Limite de login por IP ----------

async def test_el_limite_de_login_por_ip_vale_para_todos_los_servidores(redis, monkeypatch):
    monkeypatch.setattr(limiter.config, "login_rate_limit", 3)
    for _ in range(3):
        assert await limiter.allow_login_attempt("203.0.113.7")
        otro_servidor()
    # Cada intento cayo en un "servidor" distinto y sin memoria comun: aun asi el cuarto se rechaza.
    assert not await limiter.allow_login_attempt("203.0.113.7")
    assert await limiter.allow_login_attempt("198.51.100.1")


async def test_si_redis_cae_se_usa_la_memoria_local(redis, monkeypatch):
    monkeypatch.setattr(limiter.config, "login_rate_limit", 2)
    redis.fail = True
    assert await limiter.allow_login_attempt("203.0.113.7")
    assert await limiter.allow_login_attempt("203.0.113.7")
    assert not await limiter.allow_login_attempt("203.0.113.7")
    assert not shared_cache.available()  # en espera BACKOFF_SECONDS: no se insiste contra un Redis caido
    llamadas = redis.calls
    await limiter.allow_login_attempt("198.51.100.1")
    assert redis.calls == llamadas


async def test_sin_redis_url_no_se_usa_redis(monkeypatch):
    monkeypatch.setattr(shared_cache.config, "redis_url", "")
    assert not shared_cache.available()
    with pytest.raises(shared_cache.RedisUnavailable):
        await shared_cache.get_json("x")


# ---------- Bloqueo de usuarios inexistentes ----------

async def test_el_bloqueo_de_un_usuario_inexistente_se_comparte(redis, monkeypatch):
    monkeypatch.setattr(limiter.config, "login_max_attempts", 3)
    assert await limiter.register_unknown_login_failure("Fantasma") is None
    otro_servidor()
    assert await limiter.register_unknown_login_failure("fantasma ") is None
    otro_servidor()
    locked = await limiter.register_unknown_login_failure("FANTASMA")
    assert locked is not None
    otro_servidor()
    assert await limiter.unknown_login_locked_until("fantasma") is not None
    assert await limiter.unknown_login_locked_until("otro") is None
    # En Redis no queda el nombre de usuario escrito.
    assert not any("fantasma" in k.lower() for k in redis.data)


# ---------- Throttle por usuario ----------

async def test_el_throttle_se_cuenta_entre_servidores(redis):
    dependency = throttle_mod.throttle("export", limit=2, window_seconds=60)
    request = SimpleNamespace(state=SimpleNamespace(user={"sub": "u-1"}))
    await dependency(request)
    otro_servidor()
    await dependency(request)
    otro_servidor()
    with pytest.raises(Exception) as err:
        await dependency(request)
    assert getattr(err.value, "status_code", None) == 429


# ---------- Cache de permisos ----------

@pytest.fixture
def permission_queries(monkeypatch):
    calls = []

    async def user_codes(user_id):
        calls.append(user_id)
        return frozenset({"child.get"})

    monkeypatch.setattr(permissionRepository, "user_codes", user_codes)
    return calls


async def test_los_permisos_cacheados_en_redis_sirven_a_todos_los_servidores(redis, permission_queries):
    user = uuid4()
    assert await perms.user_has(user, "child.get")
    otro_servidor()
    assert await perms.user_has(user, "child.get")
    assert not await perms.user_has(user, "user.post")
    assert permission_queries == [user]


async def test_invalidar_en_un_servidor_invalida_en_todos(redis, permission_queries):
    user = uuid4()
    await perms.user_has(user, "child.get")
    await perms.invalidate_permission_cache()  # p. ej. se edito un rol en el servidor A
    otro_servidor()
    await perms.user_has(user, "child.get")  # el servidor B vuelve a consultar
    assert permission_queries == [user, user]


# ---------- Cache de lectura (HIS) ----------

async def test_read_through_guarda_y_reutiliza_incluso_false(redis, monkeypatch):
    calls = []

    async def consulta():
        calls.append(1)
        return False

    monkeypatch.setattr(guardians_repo, "_query_guardian_tables", consulta)
    assert await guardians_repo.has_guardian_tables() is False
    otro_servidor()
    assert await guardians_repo.has_guardian_tables() is False
    assert calls == [1]


async def test_si_redis_falla_al_guardar_igual_devuelve_el_valor(redis):
    async def loader():
        redis.fail = True  # cae justo despues de leer
        return {"2026": [1, 2]}

    assert await shared_cache.read_through("k", 60, loader) == {"2026": [1, 2]}


# ---------- Evidencias en S3 ----------

class FakeS3:
    def __init__(self):
        self.objects = {}

        class Errors:
            class NoSuchKey(Exception):
                pass

        self.exceptions = Errors

    def put_object(self, Bucket, Key, Body, ServerSideEncryption):
        assert ServerSideEncryption == "AES256"
        self.objects[(Bucket, Key)] = Body

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise self.exceptions.NoSuchKey(Key)
        body = self.objects[(Bucket, Key)]
        return {"Body": SimpleNamespace(read=lambda: body)}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(file_storage.config, "storage_backend", "s3")
    monkeypatch.setattr(file_storage.config, "s3_bucket", "sicna-respaldos-123")
    monkeypatch.setattr(file_storage.config, "s3_prefix", "evidencias/")
    monkeypatch.setattr(file_storage, "_s3_client", fake)
    return fake


async def test_las_evidencias_se_guardan_leen_y_borran_en_s3(s3):
    await file_storage.save_file("claims/a/b.pdf", b"%PDF-1")
    assert s3.objects == {("sicna-respaldos-123", "evidencias/claims/a/b.pdf"): b"%PDF-1"}
    assert await file_storage.read_file("claims/a/b.pdf") == b"%PDF-1"
    await file_storage.delete_file("claims/a/b.pdf")
    with pytest.raises(FileNotFoundError):
        await file_storage.read_file("claims/a/b.pdf")


@pytest.mark.parametrize("ruta", ["../x.pdf", "claims/../../x", "/etc/passwd", "claims//x", ""])
def test_s3_rechaza_rutas_fuera_del_prefijo(s3, ruta):
    with pytest.raises(ValueError):
        file_storage.s3_key(ruta)


async def test_la_descarga_verifica_el_sha256_tambien_en_s3(s3):
    import hashlib

    from src.modules.claim_evidence.domain.claim_evidence_errors import ClaimEvidenceIntegrityError
    from src.modules.claim_evidence.services.claim_evidence_verify_service import verified_content

    await file_storage.save_file("claims/a/b.pdf", b"%PDF-original")
    evidence = SimpleNamespace(id=uuid4(), storage_path="claims/a/b.pdf", sha256=hashlib.sha256(b"%PDF-original").hexdigest())
    assert await verified_content(evidence) == b"%PDF-original"
    s3.objects[("sicna-respaldos-123", "evidencias/claims/a/b.pdf")] = b"%PDF-alterado"
    with pytest.raises(ClaimEvidenceIntegrityError):
        await verified_content(evidence)


def test_nombre_de_descarga_con_tildes():
    from src.core.http.file_download import content_disposition, download

    assert content_disposition("informe.pdf") == 'attachment; filename="informe.pdf"'
    assert content_disposition("año médico.pdf") == "attachment; filename*=utf-8''a%C3%B1o%20m%C3%A9dico.pdf"
    response = download(b"%PDF", "application/pdf", "x.pdf")
    assert response.body == b"%PDF" and response.media_type == "application/pdf"

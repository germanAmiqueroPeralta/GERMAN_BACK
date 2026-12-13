from dotenv import load_dotenv
import base64
import hashlib
import hmac
import ipaddress
import logging
import os
import re
import socket

load_dotenv()

logger = logging.getLogger(__name__)


INSECURE_SECRETS = ("dev-secret-change-me", "cambia-esto-por-una-clave-larga")
JWT_ALGORITHMS = ("HS256", "HS384", "HS512")
SSL_MODES = ("disable", "prefer", "require", "verify-ca", "verify-full")
MSSQL_ENCRYPTION_MODES = ("off", "request", "require")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
# Identificador de instancia (cabecera X-Instance): texto corto y sin datos sensibles.
INSTANCE_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")


def is_local(host: str) -> bool:
    return host in LOCAL_HOSTS or host.startswith("/")


def _secret(key: str, default: str = "") -> str:
    path = os.getenv(f"{key}_FILE")
    if path:
        try:
            with open(path, encoding="utf-8") as source:
                return source.read().strip()
        except OSError as err:
            raise RuntimeError(f"No se pudo leer {key}_FILE ({path}): {err}") from err
    return os.getenv(key, default).strip()


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _hostname_id() -> str:
    """Hostname de la maquina o contenedor, reducido a caracteres seguros para una cabecera."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname())[:64] or "sicna"


class Config:
    app_env: str = os.getenv("APP_ENV", "development").strip().lower()
    dbhost: str = os.getenv("DB_HOST", "localhost")
    dbname: str = os.getenv("DB_NAME", "sicna")
    dbuser: str = os.getenv("DB_USER", "postgres")
    dbpassword: str = _secret("DB_PASSWORD")
    db_sslmode: str = os.getenv("DB_SSLMODE", "prefer").strip().lower()
    # Replica de lectura (mismo puerto, base, usuario y TLS que la principal). Vacio = todo va a la principal.
    db_read_host: str = os.getenv("DB_READ_HOST", "").strip()
    # Conexiones maximas del pool por proceso (worker) de uvicorn.
    db_pool_max_size: int = int(os.getenv("DB_POOL_MAX_SIZE", "15"))

    jwt_secret: str = _secret("JWT_SECRET")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))
    audit_chain_key_env: str = _secret("AUDIT_CHAIN_KEY")

    temp_password_hours: int = int(os.getenv("TEMP_PASSWORD_HOURS", "72"))
    session_idle_minutes: int = int(os.getenv("SESSION_IDLE_MINUTES", "30"))
    mfa_required: bool = os.getenv(
        "MFA_REQUIRED", "true" if os.getenv("APP_ENV", "").strip().lower() == "production" else "false"
    ).strip().lower() in ("1", "true", "yes", "si")
    mfa_roles: set[str] = {r.strip() for r in os.getenv("MFA_ROLES", "admin,health_staff").split(",") if r.strip()}
    mfa_issuer: str = os.getenv("MFA_ISSUER", "SICNA")
    mfa_encryption_key_env: str = _secret("MFA_ENCRYPTION_KEY")
    cookie_secure: bool = (
        os.getenv("COOKIE_SECURE", "false").lower() == "true"
        or os.getenv("APP_ENV", "").strip().lower() == "production"
    )
    # IPs o rangos CIDR de los proxies de confianza (p. ej. "127.0.0.1,::1,10.0.0.0/16,172.16.0.0/12").
    trusted_proxies: set[str] = {
        item.strip() for item in os.getenv("TRUSTED_PROXIES", "127.0.0.1,::1").split(",") if item.strip()
    }
    # Encabezado con la IP real del cliente que pone un proxy de confianza (p. ej. "cloudfront-viewer-address").
    # Solo se lee si la peticion llega desde un proxy de TRUSTED_PROXIES. Vacio = no se usa.
    client_ip_header: str = os.getenv("CLIENT_IP_HEADER", "").strip().lower()

    upload_dir: str = os.getenv("UPLOAD_DIR", "uploads")
    # Donde se guardan las evidencias: "local" (UPLOAD_DIR) o "s3" (S3_BUCKET/S3_PREFIX; con varios
    # servidores detras del ALB el disco de cada uno no sirve: un archivo subido en uno no se veria en otro).
    storage_backend: str = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    s3_bucket: str = os.getenv("S3_BUCKET", "").strip()
    s3_prefix: str = os.getenv("S3_PREFIX", "evidencias/").strip()
    s3_region: str = os.getenv("S3_REGION", os.getenv("AWS_REGION", "")).strip()

    # Redis (ElastiCache) compartido por todos los servidores: cache de lecturas y limites de intentos.
    # Vacio = todo en memoria de cada proceso (desarrollo, pruebas, un solo servidor).
    redis_url: str = _secret("REDIS_URL")

    mssql_host: str = os.getenv("MSSQL_HOST", "127.0.0.1")
    mssql_port: int = int(os.getenv("MSSQL_PORT", "1433"))
    mssql_db: str = os.getenv("MSSQL_DB", "BDHIS_MINSA")
    mssql_user: str = os.getenv("MSSQL_USER", "")
    mssql_password: str = _secret("MSSQL_PASSWORD")
    mssql_encryption: str = os.getenv("MSSQL_ENCRYPTION", "require").strip().lower()

    # Cada cuantas horas se recalcula la cobertura CRED de los ninos de HIS (Estadisticas y lista de ninos).
    his_coverage_hours: int = int(os.getenv("HIS_COVERAGE_HOURS", "24"))
    # Redes de salud (campo Red de MAESTRO_HIS_ESTABLECIMIENTO) cuyo territorio se sincroniza con HIS.
    his_networks: list[str] = [n.strip() for n in os.getenv("HIS_NETWORKS", "HUAMANGA").split(",") if n.strip()]

    public_registration: bool = os.getenv("PUBLIC_REGISTRATION", "false").lower() == "true"

    login_max_attempts: int = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
    login_lock_minutes: int = int(os.getenv("LOGIN_LOCK_MINUTES", "15"))
    login_rate_limit: int = int(os.getenv("LOGIN_RATE_LIMIT", "10"))

    # Nombre de esta replica del backend, devuelto en la cabecera X-Instance (demostracion de balanceo).
    # Sin INSTANCE_ID se usa el hostname (en Docker, el id corto del contenedor). Nunca una IP.
    instance_id: str = os.getenv("INSTANCE_ID", "").strip() or _hostname_id()

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def audit_chain_key(self) -> str:
        if self.audit_chain_key_env:
            return self.audit_chain_key_env
        return hmac.new(self.jwt_secret.encode(), b"audit-chain-v1", hashlib.sha256).hexdigest()

    @property
    def mfa_key(self) -> bytes:
        if self.mfa_encryption_key_env:
            raw = self.mfa_encryption_key_env
            return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        return hmac.new(self.jwt_secret.encode(), b"mfa-secret-box-v1", hashlib.sha256).digest()

    def problems(self) -> list[str]:
        found = []
        if self.app_env not in ("development", "production"):
            found.append("APP_ENV debe ser 'development' o 'production'")
        if not self.jwt_secret or self.jwt_secret in INSECURE_SECRETS:
            found.append("JWT_SECRET no esta configurado")
        elif len(self.jwt_secret) < 32:
            found.append("JWT_SECRET debe tener al menos 32 caracteres")
        if not self.dbpassword:
            found.append("DB_PASSWORD no esta configurado")
        if self.jwt_algorithm not in JWT_ALGORITHMS:
            found.append(f"JWT_ALGORITHM debe ser uno de: {', '.join(JWT_ALGORITHMS)}")
        if self.db_sslmode not in SSL_MODES:
            found.append(f"DB_SSLMODE debe ser uno de: {', '.join(SSL_MODES)}")
        elif self.is_production and not is_local(self.dbhost) and self.db_sslmode in ("disable", "prefer"):
            found.append("DB_SSLMODE debe ser require, verify-ca o verify-full si la BD esta en otro servidor")
        elif (
            self.is_production and self.db_read_host and not is_local(self.db_read_host)
            and self.db_sslmode in ("disable", "prefer")
        ):
            found.append("DB_SSLMODE debe ser require, verify-ca o verify-full si la replica de lectura esta en otro servidor")
        if self.mssql_encryption not in MSSQL_ENCRYPTION_MODES:
            found.append(f"MSSQL_ENCRYPTION debe ser uno de: {', '.join(MSSQL_ENCRYPTION_MODES)}")
        elif self.is_production and not is_local(self.mssql_host) and self.mssql_encryption != "require":
            found.append("MSSQL_ENCRYPTION debe ser require si HIS-MINSA esta en otro servidor")
        if self.audit_chain_key_env and len(self.audit_chain_key_env) < 32:
            found.append("AUDIT_CHAIN_KEY debe tener al menos 32 caracteres")
        elif self.is_production and not self.audit_chain_key_env:
            found.append("AUDIT_CHAIN_KEY es obligatorio en produccion (clave del HMAC de la cadena de auditoria)")
        if self.mfa_encryption_key_env:
            try:
                if len(self.mfa_key) != 32:
                    found.append("MFA_ENCRYPTION_KEY debe decodificar a 32 bytes (base64)")
            except ValueError:
                found.append("MFA_ENCRYPTION_KEY no es base64 valido")
        elif self.is_production:
            found.append("MFA_ENCRYPTION_KEY es obligatorio en produccion (python -m scripts.backup_key --generate sirve para crearla)")
        if self.storage_backend not in ("local", "s3"):
            found.append("STORAGE_BACKEND debe ser 'local' o 's3'")
        elif self.storage_backend == "s3" and not self.s3_bucket:
            found.append("S3_BUCKET es obligatorio con STORAGE_BACKEND=s3")
        if self.redis_url and not self.redis_url.startswith(("redis://", "rediss://", "unix://")):
            found.append("REDIS_URL debe empezar con redis://, rediss:// o unix://")
        elif self.is_production and self.redis_url.startswith("redis://") and not is_local(self.redis_url.split("@")[-1].split(":")[0]):
            found.append("REDIS_URL debe usar rediss:// (TLS) si Redis esta en otro servidor")
        if not INSTANCE_ID_PATTERN.fullmatch(self.instance_id) or _is_ip(self.instance_id):
            found.append("INSTANCE_ID solo admite letras, numeros, '.', '_' y '-' (maximo 64 caracteres) y no puede ser una IP")
        return found

    def ensure_valid(self) -> None:
        found = self.problems()
        if found:
            raise RuntimeError("Configuracion insegura o incompleta en el .env: " + "; ".join(found))


config = Config()

logger.info(
    "Variables de configuracion obtenidas: env=%s dbhost=%s dbname=%s dbuser=%s",
    config.app_env,
    config.dbhost,
    config.dbname,
    config.dbuser,
)

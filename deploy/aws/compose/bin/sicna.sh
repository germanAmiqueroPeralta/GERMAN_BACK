#!/bin/bash
# Operaciones de SICNA en cada EC2 de la aplicacion. Lo invocan el user-data y desplegar.ps1 (SSM Run Command).
# Todas las EC2 son iguales; cada una sabe su nombre (a, b, c) por la etiqueta SicnaServidor (IMDS).
# migrar, sembrar, his-restaurar e his-login se ejecutan solo en app-a (desplegar.ps1).
#   sicna.sh preparar      lee /sicna/* de SSM -> env 0600, login en ECR, docker compose pull
#   sicna.sh migrar        crea el rol sicna_app y aplica init.sql + migraciones (contenedor efimero)
#   sicna.sh arrancar      preparar + docker compose up -d (backend-1..backend-N) + espera a que esten sanos
#   sicna.sh sembrar       python -m scripts.seed --no-demo en backend-1; guarda las contrasenas en SSM
#   sicna.sh his-restaurar <arn-s3-del-bak>   restaura BDHIS_PRUEBA en la RDS SQL Server
#   sicna.sh his-login     crea/actualiza el login de solo lectura sicna_his_ro (db_datareader)
#   sicna.sh estado        contenedores y salud
# Nunca imprime secretos. Idempotente.
set -euo pipefail

# shellcheck disable=SC1091
. /etc/sicna.conf
APP=/opt/sicna/app
ENV_DIR=/opt/sicna/env
export SICNA_ENV_DIR="$ENV_DIR"
COMPOSE=(docker compose -f "$APP/docker-compose.ec2.yml" --env-file "$ENV_DIR/compose.env")
HIS_DB=BDHIS_PRUEBA
HIS_LOGIN=sicna_his_ro
MAX_REPLICAS=6

# Nombre de esta EC2 (etiqueta SicnaServidor, leida por IMDSv2): va en INSTANCE_ID (X-Instance: a-backend-1).
servidor_actual() {
  local token nombre
  token="$(curl -fsS -m 3 -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null || true)"
  nombre="$(curl -fsS -m 3 -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/tags/instance/SicnaServidor 2>/dev/null || true)"
  case "$nombre" in [a-z]) echo "$nombre" ;; *) echo app ;; esac
}

# IMDS (credenciales del rol) solo para el backend, que escribe las evidencias en S3: el frontend (172.28.0.20)
# y api-lb (172.28.0.10) no lo necesitan y no deben poder pedirlo (p. ej. por un SSRF). Las reglas de
# DOCKER-USER no se borran al reiniciar Docker pero si al reiniciar la EC2: se ponen en cada arranque.
bloquear_imds() {
  command -v iptables >/dev/null || dnf install -y -q iptables-nft
  iptables -N DOCKER-USER 2>/dev/null || true
  local ip
  for ip in 172.28.0.10 172.28.0.20; do
    iptables -C DOCKER-USER -s "$ip" -d 169.254.169.254 -j DROP 2>/dev/null \
      || iptables -I DOCKER-USER -s "$ip" -d 169.254.169.254 -j DROP
  done
  echo "IMDS bloqueado para frontend y api-lb"
}

ssm_value() {
  aws ssm get-parameter --region "$REGION" --with-decryption --name "$PREFIJO_SSM/$1" \
    --query Parameter.Value --output text
}

write_env_files() {
  install -d -m 700 "$ENV_DIR"
  umask 077
  # Parametro SSM -> variable. Se leen con get-parameters (no se listan en la salida).
  python3 - "$REGION" "$PREFIJO_SSM" "$ENV_DIR" "$(servidor_actual)" "$BUCKET" <<'PY'
import json, os, subprocess, sys
region, prefix, env_dir, servidor, bucket = sys.argv[1:6]
back = {
    "jwt-secret": "JWT_SECRET",
    "audit-chain-key": "AUDIT_CHAIN_KEY",
    "mfa-encryption-key": "MFA_ENCRYPTION_KEY",
    "db/app-password": "DB_PASSWORD",
    "mssql/app-password": "MSSQL_PASSWORD",
    "config/db-host": "DB_HOST",
    "config/mssql-host": "MSSQL_HOST",
}
compose = {"config/imagen-backend": "IMAGEN_BACKEND", "config/imagen-frontend": "IMAGEN_FRONTEND", "config/vpc-cidr": "VPC_CIDR"}
# Redis: se arma REDIS_URL (TLS + AUTH) con el endpoint y la contrasena; no se escriben por separado.
redis = ["redis/auth-token", "config/redis-host"]
# Opcionales: si faltan (pila anterior) se levantan 2 replicas y se asume 1 servidor, como antes.
opcionales = ["config/replicas-backend", "config/cantidad-servidores", "config/db-read-host"]
names = [f"{prefix}/{k}" for k in (*back, *compose, *redis, *opcionales)]
# SSM GetParameters acepta como maximo 10 nombres por llamada: se piden en tandas.
values = {}
for i in range(0, len(names), 10):
    out = subprocess.run(
        ["aws", "ssm", "get-parameters", "--region", region, "--with-decryption", "--names", *names[i:i + 10], "--output", "json"],
        check=True, capture_output=True, text=True,
    ).stdout
    values.update({p["Name"][len(prefix) + 1:]: p["Value"] for p in json.loads(out)["Parameters"]})
missing = [m for m in (*back, *compose, *redis) if m not in values]
if missing:
    sys.exit("Faltan parametros en SSM: " + ", ".join(f"{prefix}/{m}" for m in missing))
for key, value in values.items():
    if "\n" in value or "\r" in value:
        sys.exit(f"El parametro {prefix}/{key} tiene saltos de linea")

values["x/redis-url"] = f"rediss://:{values.pop('redis/auth-token')}@{values.pop('config/redis-host')}:6379/0"
back["x/redis-url"] = "REDIS_URL"
# Replica de lectura: vacio ("ninguna" o pila anterior) = la app lee de la principal.
lectura = values.pop("config/db-read-host", "ninguna").strip()
values["x/db-read-host"] = "" if lectura == "ninguna" else lectura
back["x/db-read-host"] = "DB_READ_HOST"
values.update({"x/servidor": servidor, "x/bucket": bucket, "x/region": region})
compose.update({"x/servidor": "SERVIDOR", "x/bucket": "S3_BUCKET", "x/region": "AWS_REGION"})

# ---- Dimensionamiento (no secreto): N replicas -> perfil de compose, lista de api-lb, pool y memoria.
replicas = values.pop("config/replicas-backend", "2").strip()
if not replicas.isdigit() or not 1 <= int(replicas) <= 6:
    sys.exit(f"{prefix}/config/replicas-backend debe ser un entero de 1 a 6 (valor: {replicas!r})")
n = int(replicas)
servidores = values.pop("config/cantidad-servidores", "1").strip()
if not servidores.isdigit() or not 1 <= int(servidores) <= 3:
    sys.exit(f"{prefix}/config/cantidad-servidores debe ser 1, 2 o 3 (valor: {servidores!r})")
s = int(servidores)
# 1 proceso de uvicorn por replica (ver docker-compose.ec2.yml): con 2 vCPU, N replicas ya son N procesos.
# Con 1 solo backend por EC2, ese backend usa 2 procesos para aprovechar las 2 vCPU.
workers = 2 if n == 1 else 1
# PostgreSQL db.t4g.micro: max_connections = DBInstanceClassMemory/9531392 ~ 85-110 (3 reservadas).
# Presupuesto de 60 conexiones de pool para la app, repartido entre TODOS los procesos de TODAS las EC2;
# el resto queda para la conexion del lider de cada proceso (leader.py, fuera del pool), migraciones/seed
# (compose run) y administracion. 3 EC2 x 1 backend x 2 procesos = 6 procesos -> pool 10 (60 + 6 del lider).
procesos = s * n * workers
pool = max(3, min(15, 60 // procesos))
if procesos * (pool + 1) > 75:
    sys.exit(f"{s} servidores x {n} replicas = {procesos} procesos no caben en las conexiones de db.t4g.micro: usa menos replicas o una RDS mayor")
with open("/proc/meminfo") as f:
    mem_mb = next(int(l.split()[1]) // 1024 for l in f if l.startswith("MemTotal:"))
if mem_mb >= 3500:
    # c7i-flex.large (4 GB) / m7i-flex.large (8 GB). Reserva ~1,3 GB para el SO, Docker, page cache y los
    # contenedores efimeros (migrar/sembrar). Un proceso de uvicorn de SICNA usa ~150-300 MB: 768 MB de
    # tope deja margen para picos (consultas HIS grandes, exportaciones).
    mem_front, mem_lb = 768, 128
    mem_back = min(768, (mem_mb - mem_front - mem_lb - 1300) // n)
else:
    # t3.micro / t3.small / t8i.*: los valores historicos (con 2 GB de swap).
    # Con 1 solo backend (2 procesos) en t3.small (2 GB) se le da el doble.
    mem_front, mem_lb = 384, 64
    mem_back = 640 if n == 1 and mem_mb >= 1800 else 320
if mem_back < 256:
    sys.exit(f"{n} replicas no caben en {mem_mb} MB de RAM ({mem_back} MB por replica): usa menos replicas o una instancia mayor")
values.update({
    "x/perfiles": f"r{n}",
    "x/replicas": str(n),
    "x/upstreams": " ".join(f"backend-{k}:8000" for k in range(1, n + 1)),
    "x/workers": str(workers),
    "x/pool": str(pool),
    "x/mem-back": f"{mem_back}m",
    "x/mem-front": f"{mem_front}m",
    "x/mem-lb": f"{mem_lb}m",
})
compose.update({
    "x/perfiles": "COMPOSE_PROFILES", "x/replicas": "REPLICAS_BACKEND", "x/upstreams": "API_UPSTREAMS",
    "x/workers": "WEB_CONCURRENCY_BACKEND", "x/pool": "DB_POOL_MAX_SIZE_BACKEND",
    "x/mem-back": "MEM_BACKEND", "x/mem-front": "MEM_FRONTEND", "x/mem-lb": "MEM_API_LB",
})

def write(path, mapping):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        for key, var in mapping.items():
            valor = values[key]
            # Valores con espacios (API_UPSTREAMS) entre comillas para el --env-file de compose.
            f.write(f'{var}="{valor}"\n' if " " in valor else f"{var}={valor}\n")
    os.replace(tmp, path)
write(os.path.join(env_dir, "back.env"), back)
write(os.path.join(env_dir, "compose.env"), compose)
print("archivos de entorno escritos (0600): back.env, compose.env")
print(f"servidor {servidor} (1 de {s}); dimensionamiento: {n} replicas x {workers} proceso(s), pool PostgreSQL "
      f"{pool}/proceso ({n * workers * pool} + {n * workers} del lider en esta EC2; {procesos * (pool + 1)} en total), "
      f"memoria backend {mem_back} MB c/u, frontend {mem_front} MB, api-lb {mem_lb} MB (RAM {mem_mb} MB)")
PY
  umask 022
  cargar_dimension
}

# Valor de una variable de compose.env (sin comillas). compose.env no tiene secretos.
leer_compose_env() {
  grep "^$1=" "$ENV_DIR/compose.env" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '"'
}

# COMPOSE_PROFILES se exporta ademas de estar en compose.env: asi cualquier version de compose activa rN.
cargar_dimension() {
  REPLICAS="$(leer_compose_env REPLICAS_BACKEND)"
  case "$REPLICAS" in [1-6]) ;; *) REPLICAS=2 ;; esac
  export COMPOSE_PROFILES="r$REPLICAS"
}

servicios_backend() {
  seq -f 'backend-%g' 1 "$REPLICAS"
}

# Al bajar de N a M replicas, backend-(M+1)..backend-6 quedan fuera del perfil activo y compose no los
# considera huerfanos (siguen declarados): se borran aqui por su etiqueta de servicio.
quitar_replicas_sobrantes() {
  local k ids
  for k in $(seq $((REPLICAS + 1)) "$MAX_REPLICAS"); do
    ids="$(docker ps -aq --filter "label=com.docker.compose.project=sicna" --filter "label=com.docker.compose.service=backend-$k")"
    if [ -n "$ids" ]; then
      # shellcheck disable=SC2086
      docker rm -f $ids >/dev/null
      echo "replica sobrante backend-$k detenida y borrada"
    fi
  done
}

ecr_login() {
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRO" >/dev/null
  echo "login en ECR correcto"
}

preparar() {
  write_env_files
  ecr_login
  "${COMPOSE[@]}" pull --quiet
  echo "imagenes descargadas"
}

backend_image() {
  grep '^IMAGEN_BACKEND=' "$ENV_DIR/compose.env" | cut -d= -f2-
}

migrar() {
  if [ -f "$ENV_DIR/back.env" ]; then cargar_dimension; else write_env_files; fi
  DB_ADMIN_USER="$PG_ADMIN_USER"
  DB_ADMIN_PASSWORD="$(ssm_value db/admin-password)"
  export DB_ADMIN_USER DB_ADMIN_PASSWORD
  echo "== rol de la aplicacion (sicna_app)"
  "${COMPOSE[@]}" run --rm --no-deps -T -e DB_ADMIN_USER -e DB_ADMIN_PASSWORD \
    -v "$APP/tools:/tools:ro" backend-1 python /tools/pg_bootstrap.py
  echo "== migraciones (init.sql + migrations/) como $PG_ADMIN_USER"
  "${COMPOSE[@]}" run --rm --no-deps -T -e DB_ADMIN_USER -e DB_ADMIN_PASSWORD backend-1 python scripts/migrate.py
  unset DB_ADMIN_PASSWORD
}

esperar_sanos() {
  local intento
  for intento in $(seq 1 40); do
    local pendientes=0
    for c in $(servicios_backend) api-lb frontend; do
      local id estado
      id="$("${COMPOSE[@]}" ps -q "$c" || true)"
      estado="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo ausente)"
      [ "$estado" = "healthy" ] || pendientes=$((pendientes + 1))
    done
    if [ "$pendientes" -eq 0 ]; then echo "contenedores sanos"; return 0; fi
    sleep 6
  done
  echo "Algun contenedor no quedo sano:" >&2
  "${COMPOSE[@]}" ps >&2
  "${COMPOSE[@]}" logs --tail 40 backend-1 >&2 || true
  return 1
}

arrancar() {
  preparar
  quitar_replicas_sobrantes
  bloquear_imds
  "${COMPOSE[@]}" up -d --remove-orphans
  esperar_sanos
  echo "replicas activas: $(servicios_backend | tr '\n' ' ')(perfil $COMPOSE_PROFILES)"
  "${COMPOSE[@]}" ps
}

sembrar() {
  local salida ruta usuario clave tmp
  salida="$("${COMPOSE[@]}" exec -T backend-1 python -m scripts.seed --no-demo)"
  # En produccion el seed no imprime contrasenas, solo la ruta del archivo temporal.
  echo "$salida"
  ruta="$(printf '%s\n' "$salida" | sed -n 's/.*guardadas en \(\/[^ ]*\) .*/\1/p' | tail -n 1)"
  if [ -z "$ruta" ]; then
    echo "No se generaron contrasenas nuevas (los usuarios ya existian)."
    return 0
  fi
  tmp="$(mktemp)"
  chmod 600 "$tmp"
  "${COMPOSE[@]}" exec -T backend-1 cat "$ruta" | grep -v '^#' > "$tmp.lista" || true
  chmod 600 "$tmp.lista"
  while IFS=$'\t' read -r usuario clave; do
    [ -n "$usuario" ] || continue
    printf '%s' "$clave" > "$tmp"
    aws ssm put-parameter --region "$REGION" --name "$PREFIJO_SSM/usuarios/$usuario" --type SecureString \
      --overwrite --value "file://$tmp" >/dev/null
    echo "contrasena inicial de '$usuario' guardada en SSM: $PREFIJO_SSM/usuarios/$usuario"
  done < "$tmp.lista"
  shred -u "$tmp" "$tmp.lista" 2>/dev/null || rm -f "$tmp" "$tmp.lista"
  "${COMPOSE[@]}" exec -T backend-1 rm -f "$ruta"
  echo "archivo temporal de credenciales borrado del contenedor"
}

his_env() {
  MSSQL_HOST="$(ssm_value config/mssql-host)"
  MSSQL_ADMIN_USER="$MSSQL_ADMIN_USER"
  MSSQL_ADMIN_PASSWORD="$(ssm_value mssql/admin-password)"
  export MSSQL_HOST MSSQL_ADMIN_USER MSSQL_ADMIN_PASSWORD
}

his_tool() {
  [ -f "$ENV_DIR/compose.env" ] || write_env_files
  docker run --rm -e MSSQL_HOST -e MSSQL_ADMIN_USER -e MSSQL_ADMIN_PASSWORD -e MSSQL_APP_PASSWORD \
    -v "$APP/tools:/tools:ro" "$(backend_image)" python /tools/mssql_admin.py "$@"
}

his_restaurar() {
  local arn="${1:?falta el ARN S3 del .bak}"
  his_env
  his_tool restaurar --db "$HIS_DB" --s3-arn "$arn"
}

his_login() {
  his_env
  MSSQL_APP_PASSWORD="$(ssm_value mssql/app-password)"
  export MSSQL_APP_PASSWORD
  his_tool login-lectura --db "$HIS_DB" --login "$HIS_LOGIN"
}

estado() {
  if [ -f "$ENV_DIR/compose.env" ]; then cargar_dimension; fi
  echo "servidor $(leer_compose_env SERVIDOR); replicas configuradas: ${REPLICAS:-?} (perfil ${COMPOSE_PROFILES:-?})"
  "${COMPOSE[@]}" ps
  free -m
  df -h / | tail -n 1
}

accion="${1:-}"
shift || true
case "$accion" in
  preparar) preparar ;;
  migrar) migrar ;;
  arrancar) arrancar ;;
  sembrar) sembrar ;;
  his-restaurar) his_restaurar "$@" ;;
  his-login) his_login ;;
  estado) estado ;;
  *) echo "uso: $0 {preparar|migrar|arrancar|sembrar|his-restaurar <arn>|his-login|estado}" >&2; exit 2 ;;
esac

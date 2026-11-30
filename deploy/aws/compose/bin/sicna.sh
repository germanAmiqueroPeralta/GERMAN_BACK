#!/bin/bash
# Operaciones de SICNA en la EC2. Lo invocan el user-data y desplegar.ps1 (SSM Run Command).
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

ssm_value() {
  aws ssm get-parameter --region "$REGION" --with-decryption --name "$PREFIJO_SSM/$1" \
    --query Parameter.Value --output text
}

write_env_files() {
  install -d -m 700 "$ENV_DIR"
  umask 077
  # Parametro SSM -> variable. Se leen con get-parameters (no se listan en la salida).
  python3 - "$REGION" "$PREFIJO_SSM" "$ENV_DIR" <<'PY'
import json, os, subprocess, sys
region, prefix, env_dir = sys.argv[1:4]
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
# Opcional: si falta (pila anterior a ReplicasBackend) se levantan 2 replicas, como antes.
opcionales = ["config/replicas-backend"]
names = [f"{prefix}/{k}" for k in (*back, *compose, *opcionales)]
# SSM GetParameters acepta como maximo 10 nombres por llamada: se piden en tandas.
values = {}
for i in range(0, len(names), 10):
    out = subprocess.run(
        ["aws", "ssm", "get-parameters", "--region", region, "--with-decryption", "--names", *names[i:i + 10], "--output", "json"],
        check=True, capture_output=True, text=True,
    ).stdout
    values.update({p["Name"][len(prefix) + 1:]: p["Value"] for p in json.loads(out)["Parameters"]})
missing = [m for m in (*back, *compose) if m not in values]
if missing:
    sys.exit("Faltan parametros en SSM: " + ", ".join(f"{prefix}/{m}" for m in missing))
for key, value in values.items():
    if "\n" in value or "\r" in value:
        sys.exit(f"El parametro {prefix}/{key} tiene saltos de linea")

# ---- Dimensionamiento (no secreto): N replicas -> perfil de compose, lista de api-lb, pool y memoria.
replicas = values.pop("config/replicas-backend", "2").strip()
if not replicas.isdigit() or not 2 <= int(replicas) <= 6:
    sys.exit(f"{prefix}/config/replicas-backend debe ser un entero de 2 a 6 (valor: {replicas!r})")
n = int(replicas)
# 1 proceso de uvicorn por replica (ver docker-compose.ec2.yml): con 2 vCPU, N replicas ya son N procesos.
workers = 1
# PostgreSQL db.t4g.micro: max_connections = DBInstanceClassMemory/9531392 ~ 85-110 (3 reservadas).
# Presupuesto de 60 conexiones de pool para la app; el resto queda para la conexion del lider de cada
# proceso (leader.py, fuera del pool), migraciones/seed (compose run) y administracion.
pool = max(5, min(15, 60 // (n * workers)))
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
    mem_front, mem_lb, mem_back = 384, 64, 320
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
print(f"dimensionamiento: {n} replicas x {workers} proceso(s), pool PostgreSQL {pool}/proceso "
      f"({n * workers * pool} + {n * workers} del lider), memoria backend {mem_back} MB c/u, "
      f"frontend {mem_front} MB, api-lb {mem_lb} MB (RAM {mem_mb} MB)")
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
  case "$REPLICAS" in [2-6]) ;; *) REPLICAS=2 ;; esac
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
  echo "replicas configuradas: ${REPLICAS:-?} (perfil ${COMPOSE_PROFILES:-?})"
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

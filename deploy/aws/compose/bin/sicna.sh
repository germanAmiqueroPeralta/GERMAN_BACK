#!/bin/bash
# Operaciones de SICNA en la EC2. Lo invocan el user-data y desplegar.ps1 (SSM Run Command).
#   sicna.sh preparar      lee /sicna/* de SSM -> env 0600, login en ECR, docker compose pull
#   sicna.sh migrar        crea el rol sicna_app y aplica init.sql + migraciones (contenedor efimero)
#   sicna.sh arrancar      preparar + docker compose up -d + espera a que esten sanos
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
names = [f"{prefix}/{k}" for k in (*back, *compose)]
out = subprocess.run(
    ["aws", "ssm", "get-parameters", "--region", region, "--with-decryption", "--names", *names, "--output", "json"],
    check=True, capture_output=True, text=True,
).stdout
data = json.loads(out)
values = {p["Name"][len(prefix) + 1:]: p["Value"] for p in data["Parameters"]}
missing = [m for m in (*back, *compose) if m not in values]
if missing:
    sys.exit("Faltan parametros en SSM: " + ", ".join(f"{prefix}/{m}" for m in missing))
for key, value in values.items():
    if "\n" in value or "\r" in value:
        sys.exit(f"El parametro {prefix}/{key} tiene saltos de linea")
def write(path, mapping):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        for key, var in mapping.items():
            f.write(f"{var}={values[key]}\n")
    os.replace(tmp, path)
write(os.path.join(env_dir, "back.env"), back)
write(os.path.join(env_dir, "compose.env"), compose)
print("archivos de entorno escritos (0600): back.env, compose.env")
PY
  umask 022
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
  [ -f "$ENV_DIR/back.env" ] || write_env_files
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
    for c in backend-1 backend-2 api-lb frontend; do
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
  "${COMPOSE[@]}" up -d --remove-orphans
  esperar_sanos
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

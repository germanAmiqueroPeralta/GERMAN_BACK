#!/bin/bash
# Operaciones de SICNA en la instancia de Lightsail (adaptado de deploy/aws/compose/bin/sicna.sh).
# Lo invoca desplegar.ps1 por SSH con sudo. Sin SSM ni ECR: las imagenes llegan por scp y los secretos
# los copia desplegar.ps1 a /opt/sicna/env/*.env (0600, root).
#   sicna.sh preparar        verifica los .env, carga las imagenes subidas (docker load) y baja caddy/mssql
#   sicna.sh sqlserver       arranca solo el contenedor de SQL Server y espera a que este sano
#   sicna.sh migrar          crea el rol sicna_app y aplica init.sql + migraciones (contenedor efimero)
#   sicna.sh arrancar        docker compose up -d + espera a que todos esten sanos
#   sicna.sh sembrar         python -m scripts.seed --no-demo; deja las contrasenas en /opt/sicna/env/usuarios-nuevos.txt
#   sicna.sh his-restaurar [--reemplazar]  RESTORE de /opt/sicna/carga/BDHIS_PRUEBA.bak en el contenedor sqlserver (WITH MOVE)
#   sicna.sh his-login       crea/actualiza sicna_his_ro (solo db_datareader) y verifica que no pueda escribir
#   sicna.sh his-verificar   lectura real por sqlserver_fetch (backend-1) + intento de escritura rechazado
#   sicna.sh estado          contenedores, memoria y disco
# Nunca imprime secretos. Idempotente.
set -euo pipefail

APP=/opt/sicna/app
ENV_DIR=/opt/sicna/env
CARGA=/opt/sicna/carga
export SICNA_ENV_DIR="$ENV_DIR" SICNA_DIR_CARGA="$CARGA"
COMPOSE=(docker compose -f "$APP/docker-compose.lightsail.yml" --env-file "$ENV_DIR/compose.env")
HIS_DB=BDHIS_PRUEBA
HIS_LOGIN=sicna_his_ro
SERVICIOS=(sqlserver backend-1 backend-2 api-lb frontend borde)

requiere_env() {
  local f
  for f in back.env compose.env mssql.env admin.env; do
    if [ ! -s "$ENV_DIR/$f" ]; then echo "Falta $ENV_DIR/$f (lo copia desplegar.ps1)" >&2; exit 1; fi
  done
  chmod 700 "$ENV_DIR"
  chmod 600 "$ENV_DIR"/*.env
}

# Lee VARIABLE=valor de un .env sin imprimirlo (solo letras, digitos, - y _ en los secretos generados).
valor_env() {
  local archivo="$1" nombre="$2"
  sed -n "s/^${nombre}=//p" "$ENV_DIR/$archivo" | tail -n 1
}

preparar() {
  requiere_env
  install -d -m 700 "$CARGA"
  local img
  shopt -s nullglob
  for img in "$CARGA"/imagen-*.tar.gz; do
    echo "cargando $(basename "$img")..."
    gunzip -c "$img" | docker load --quiet
    rm -f "$img"
  done
  shopt -u nullglob
  # Las imagenes propias ya estan cargadas; solo se bajan las de terceros (fijadas por digest).
  "${COMPOSE[@]}" pull --quiet sqlserver api-lb borde
  echo "imagenes listas"
}

estado_salud() {
  local id
  id="$("${COMPOSE[@]}" ps -q "$1" 2>/dev/null || true)"
  if [ -z "$id" ]; then echo ausente; return; fi
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo ausente
}

esperar_sanos() {
  local intento c pendientes
  for intento in $(seq 1 60); do
    pendientes=0
    for c in "$@"; do
      [ "$(estado_salud "$c")" = "healthy" ] || pendientes=$((pendientes + 1))
    done
    if [ "$pendientes" -eq 0 ]; then echo "sanos: $*"; return 0; fi
    sleep 5
  done
  echo "Algun contenedor no quedo sano (intento $intento):" >&2
  "${COMPOSE[@]}" ps >&2
  for c in "$@"; do "${COMPOSE[@]}" logs --tail 30 "$c" >&2 || true; done
  return 1
}

sqlserver() {
  requiere_env
  "${COMPOSE[@]}" up -d sqlserver
  esperar_sanos sqlserver
}

migrar() {
  requiere_env
  DB_ADMIN_USER="$(valor_env admin.env DB_ADMIN_USER)"
  DB_ADMIN_PASSWORD="$(valor_env admin.env DB_ADMIN_PASSWORD)"
  export DB_ADMIN_USER DB_ADMIN_PASSWORD
  echo "== rol de la aplicacion (sicna_app)"
  "${COMPOSE[@]}" run --rm --no-deps -T -e DB_ADMIN_USER -e DB_ADMIN_PASSWORD \
    -v "$APP/tools:/tools:ro" backend-1 python /tools/pg_bootstrap.py
  echo "== migraciones (init.sql + migrations/) como $DB_ADMIN_USER"
  "${COMPOSE[@]}" run --rm --no-deps -T -e DB_ADMIN_USER -e DB_ADMIN_PASSWORD backend-1 python scripts/migrate.py
  unset DB_ADMIN_PASSWORD
}

arrancar() {
  requiere_env
  "${COMPOSE[@]}" up -d --remove-orphans
  esperar_sanos "${SERVICIOS[@]}"
  "${COMPOSE[@]}" ps
}

sembrar() {
  local salida ruta destino
  salida="$("${COMPOSE[@]}" exec -T backend-1 python -m scripts.seed --no-demo)"
  # En produccion el seed no imprime contrasenas, solo la ruta del archivo temporal.
  echo "$salida"
  ruta="$(printf '%s\n' "$salida" | sed -n 's/.*guardadas en \(\/[^ ]*\) .*/\1/p' | tail -n 1)"
  if [ -z "$ruta" ]; then
    echo "No se generaron contrasenas nuevas (los usuarios ya existian)."
    return 0
  fi
  destino="$ENV_DIR/usuarios-nuevos.txt"
  umask 077
  "${COMPOSE[@]}" exec -T backend-1 cat "$ruta" | grep -v '^#' > "$destino.tmp" || true
  mv -f "$destino.tmp" "$destino"
  chmod 600 "$destino"
  umask 022
  "${COMPOSE[@]}" exec -T backend-1 rm -f "$ruta"
  echo "contrasenas iniciales en $destino (0600); archivo temporal del contenedor borrado"
}

mssql_admin_env() {
  MSSQL_HOST=sqlserver
  MSSQL_ADMIN_USER=sa
  MSSQL_ADMIN_PASSWORD="$(valor_env mssql.env MSSQL_SA_PASSWORD)"
  export MSSQL_HOST MSSQL_ADMIN_USER MSSQL_ADMIN_PASSWORD
}

# Herramienta de administrador en un contenedor efimero de la imagen del backend, en la red de Compose.
his_tool() {
  "${COMPOSE[@]}" run --rm --no-deps -T -e MSSQL_HOST -e MSSQL_ADMIN_USER -e MSSQL_ADMIN_PASSWORD -e MSSQL_APP_PASSWORD \
    -v "$APP/tools:/tools:ro" backend-1 python "$@"
}

his_restaurar() {
  requiere_env
  [ -s "$CARGA/$HIS_DB.bak" ] || { echo "Falta $CARGA/$HIS_DB.bak" >&2; exit 1; }
  # El contenedor de SQL Server (usuario mssql de la imagen) lee el .bak por el montaje /carga (solo lectura).
  chmod 755 "$CARGA"
  chmod 644 "$CARGA/$HIS_DB.bak"
  sqlserver
  mssql_admin_env
  # "$@" admite --reemplazar (desplegar.ps1 -RehacerHis): RESTORE ... WITH REPLACE.
  his_tool /tools/mssql_restaurar.py restaurar --db "$HIS_DB" --bak "/carga/$HIS_DB.bak" "$@"
  unset MSSQL_ADMIN_PASSWORD
}

his_login() {
  requiere_env
  mssql_admin_env
  MSSQL_APP_PASSWORD="$(valor_env back.env MSSQL_PASSWORD)"
  export MSSQL_APP_PASSWORD
  # Mismo script que en AWS (deploy/aws/compose/tools/mssql_admin.py): solo db_datareader + verificacion.
  his_tool /tools/mssql_admin.py login-lectura --db "$HIS_DB" --login "$HIS_LOGIN"
  his_tool /tools/mssql_restaurar.py verificar-lectura --db "$HIS_DB" --login "$HIS_LOGIN"
  unset MSSQL_ADMIN_PASSWORD MSSQL_APP_PASSWORD
}

his_verificar() {
  requiere_env
  # Lectura real por el unico punto de acceso de la app (sqlserver_fetch, guarda SELECT/WITH).
  "${COMPOSE[@]}" exec -T backend-1 python -c \
    "import asyncio;from src.core.db.sqlserver import sqlserver_fetch as f;r=asyncio.run(f('SELECT TOP 3 name FROM sys.tables ORDER BY name'));print(f'HIS: {len(r)} filas leidas como $HIS_LOGIN')"
  MSSQL_HOST=sqlserver
  MSSQL_APP_PASSWORD="$(valor_env back.env MSSQL_PASSWORD)"
  export MSSQL_HOST MSSQL_APP_PASSWORD
  his_tool /tools/mssql_restaurar.py verificar-lectura --db "$HIS_DB" --login "$HIS_LOGIN"
  unset MSSQL_APP_PASSWORD
}

estado() {
  "${COMPOSE[@]}" ps
  docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'
  free -m
  df -h / | tail -n 1
}

accion="${1:-}"
shift || true
case "$accion" in
  preparar) preparar ;;
  sqlserver) sqlserver ;;
  migrar) migrar ;;
  arrancar) arrancar ;;
  sembrar) sembrar ;;
  his-restaurar) his_restaurar "$@" ;;
  his-login) his_login ;;
  his-verificar) his_verificar ;;
  estado) estado ;;
  *) echo "uso: $0 {preparar|sqlserver|migrar|arrancar|sembrar|his-restaurar [--reemplazar]|his-login|his-verificar|estado}" >&2; exit 2 ;;
esac

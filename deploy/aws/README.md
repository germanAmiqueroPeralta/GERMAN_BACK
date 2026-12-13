# Despliegue de SICNA en AWS (CloudFormation, us-east-2)

Despliegue económico de demostración para una cuenta nueva con el **plan gratuito de AWS** (US$ 100 de
créditos). Todo se crea con una sola pila de CloudFormation (`sicna`) y se opera con scripts de
PowerShell desde Windows. **Ningún script se ejecuta contra AWS sin preguntarte antes (S/N).**

```
deploy/aws/
├── cloudformation/sicna.yaml          plantilla (red, 2-3 EC2, ALB, CloudFront, Redis, RDS, S3, ECR, IAM)
├── compose/                           lo que corre en cada EC2 (se sube a s3://<bucket>/deploy/)
│   ├── docker-compose.ec2.yml         frontend + backend-1..backend-N (N = ReplicasBackend, 2-6) + api-lb
│   ├── Caddyfile.api-lb               balanceador interno frontend -> backends
│   ├── bin/sicna.sh                   preparar | migrar | arrancar | sembrar | his-restaurar | his-login | estado
│   └── tools/                         pg_bootstrap.py (rol sicna_app), mssql_admin.py (restaurar HIS + login solo lectura)
├── scripts/                           comunes, desplegar, estado, apagar, encender, borrar (.ps1)
└── local/                             simulación de la arquitectura en tu PC (simular.ps1)
```

## Arquitectura

```
                 Internet (HTTPS)
                        │
         ┌──────────────▼───────────────┐
         │ CloudFront  dxxxx.cloudfront.net   redirige HTTP->HTTPS, sin caché salvo /_next/static/*
         │ AllViewerAndCloudFrontHeaders: Host, cookies, query, CloudFront-Viewer-Address; + X-Origin-Verify
         └──────────────┬───────────────┘
                        │ HTTP :80 (solo IPs de CloudFront: lista de prefijos administrada)
 VPC 10.20.0.0/16       │
 ┌──────────────────────▼──────────────────────────────────────────────────────────┐
 │ ALB público (2 zonas)   sin cabecera secreta -> 403                                │
 │   /api, /api/*  -> grupo "api": app-a:8001, app-b:8001, app-c:8001 (1 backend por EC2)
 │   resto         -> grupo "frontend": app-a:3000 + app-b:3000 + app-c:3000          │
 │                                                                                    │
 │  Zona A: EC2 app-a (t3.small)                Zona B: EC2 app-b (t3.small)          │
 │  ┌───────────────────────────────┐           ┌───────────────────────────────┐    │
 │  │ frontend -> api-lb (Caddy)     │           │ frontend -> api-lb (Caddy)     │    │
 │  │ a-backend-1 (2 procesos)       │           │ b-backend-1 (2 procesos)       │    │
 │  └───────┬───────────────┬───────┘           └───────┬───────────────┬───────┘    │
 │  Zona A: EC2 app-c (t3.small): frontend, api-lb, c-backend-1 (igual a las otras)     │
 │  Subredes privadas (sin salida a Internet, sin NAT)                               │
 │   ElastiCache Redis cache.t4g.micro (TLS + AUTH): caché de lectura (permisos, HIS) │
 │     y contadores de login/throttle compartidos por las dos EC2                     │
 │   RDS PostgreSQL db.t4g.micro (sicna)      RDS SQL Server Express db.t3.micro      │
 │   TLS obligatorio, solo desde las EC2      BDHIS_PRUEBA, login sicna_his_ro        │
 └────────────────────────────────────────────────────────────────────────────────────┘
   S3 sicna-respaldos-<cuenta>: evidencias/ (archivos de reclamos, compartidos por las EC2),
      his/BDHIS_PRUEBA.bak (RDS lo lee vía SQLSERVER_BACKUP_RESTORE) y deploy/
   ECR sicna-back / sicna-front (se conservan las 3 últimas imágenes)
   SSM Parameter Store /sicna/* (SecureString): secretos, contraseña de Redis y contraseñas iniciales
```

### Varios servidores: qué se comparte y dónde

Con 2 o 3 EC2 detrás del ALB, una petición puede caer en cualquiera. Nada que deba verse igual en
todas vive en la memoria o el disco de una sola:

| Estado | Dónde vive | Sin esto |
|---|---|---|
| Datos de SICNA | RDS PostgreSQL | — |
| Evidencias de reclamos (archivos) | S3 `evidencias/` (`STORAGE_BACKEND=s3`) | un archivo subido en app-a no se vería desde app-b |
| Caché de permisos (30 s) | Redis; se invalida en todas al editar roles/permisos/usuarios | un rol editado en app-a seguiría viejo en app-b |
| Caché de lecturas de HIS (meses, establecimientos, tablas) | Redis (5-10 min) | cada proceso de cada EC2 consultaría HIS por su cuenta |
| Límite de intentos de login por IP, bloqueo de usuarios inexistentes, throttle | Redis | con N EC2 el límite real sería N veces el configurado |
| Tareas de fondo (auditoría, cobertura HIS) | un solo proceso de todas las EC2 (advisory lock de PostgreSQL) | — |

Si Redis no responde, la app sigue funcionando con la memoria de cada proceso (como antes) y lo
reintenta a los 30 s (`src/core/cache/shared_cache.py`). Las conexiones a PostgreSQL se reparten entre
todas las EC2: `sicna.sh` calcula el pool con `CantidadServidores x ReplicasBackend` (3 EC2 x 1 backend x 2 procesos -> 10 por proceso, 66 conexiones).

`X-Instance` identifica servidor y réplica (`a-backend-3`, `b-backend-1`): la prueba de humo de
`desplegar.ps1` comprueba que el ALB reparte entre las réplicas de **todas** las EC2.

El backend usa el rol de la EC2 para S3 (IMDSv2 con 2 saltos). `sicna.sh` bloquea con iptables el acceso
a IMDS desde el frontend y `api-lb` (IPs fijas 172.28.0.20 y .10), así solo el backend obtiene credenciales.

### Decisiones

- **Sin NAT Gateway** (~US$ 33/mes): la EC2 está en una subred pública con IP pública (ECR, SSM y
  GitHub por Internet) y su grupo de seguridad solo admite al ALB; las RDS están en subredes
  privadas que no tienen salida porque no la necesitan.
- **Frontend → backend balanceado**: el ALB balancea lo que entra por `/api/*`, pero el frontend
  llama al backend desde el servidor (server actions). Para que esas llamadas también se repartan
  entre las N réplicas, sin salir de la EC2 ni pagar tráfico, hay un contenedor `api-lb` (Caddy)
  en la red de Docker: round robin, health check `GET /api` y reintento solo si no pudo conectar.
  `api-lb` reenvía el `X-Forwarded-For` que pone el frontend sin agregar nada.
- **IP real del cliente** (rate limit de login y auditoría): CloudFront siempre sobrescribe la
  cabecera `CloudFront-Viewer-Address` con la IP del navegador. La reenvía porque la política de
  origen es `AllViewerAndCloudFrontHeaders-2022-06`. El ALB solo admite a CloudFront (lista de
  prefijos), así que esa cabecera es confiable.
  - `CLIENT_IP_HEADER=cloudfront-viewer-address` en el **frontend**: Next toma de ahí la IP y la
    envía al backend como `X-Forwarded-For`.
  - `CLIENT_IP_HEADER=cloudfront-viewer-address` en el **backend**: se lee solo si el peer TCP es
    de confianza, como el ALB en las peticiones `/api/*` directas.
  - `TRUSTED_PROXIES=127.0.0.1,::1,<CidrVpc>,172.28.0.0/24` admite IPs y rangos CIDR. `<CidrVpc>`
    cubre al ALB y sale de `/sicna/config/vpc-cidr`; `172.28.0.0/24` es la subred fija de la red de
    Compose (`api-lb`). Si no hay cabecera, el backend recorre `X-Forwarded-For` de derecha a
    izquierda saltando los proxies de confianza.
  - El ALB usa `xff_header_processing.mode=preserve`, de modo que `X-Forwarded-For` termina igual
    en la IP del navegador, como respaldo.
  - En la simulación local no hay CloudFront: `CLIENT_IP_HEADER` va vacío y `TRUSTED_PROXIES` incluye
    la subred de la red de Compose (`172.29.0.0/24`).
- **Server actions y Origin/Host**: Next 16 rechaza una server action si el host de `Origin` no
  coincide con `X-Forwarded-Host` o `Host` (`node_modules/next/dist/docs/.../serverActions.md`).
  `allowedOrigins` se fija al construir (`next.config.ts`) y no admite variables de entorno; como
  el dominio `*.cloudfront.net` no se conoce antes de crear la pila, se usa la política de origen
  **AllViewerAndCloudFrontHeaders-2022-06** de CloudFront, que reenvía el `Host` del navegador. Next recibe
  `Host: dxxxx.cloudfront.net` y eso coincide con el `Origin`. No hay que cambiar código.
- **Cookies `Secure` / `__Host-`**: en producción, backend y frontend las marcan `Secure`. El navegador
  solo habla HTTPS con CloudFront, así que funcionan. El tramo CloudFront → ALB → EC2 va por HTTP
  porque, sin dominio propio, no hay certificado para el ALB. Lo protegen la lista de prefijos de
  CloudFront y la cabecera secreta `X-Origin-Verify` (sin ella el ALB responde 403).
- **Secretos**: los genera `desplegar.ps1` y van a SSM SecureString (gratis); las RDS los leen con
  `{{resolve:ssm-secure:...}}`. En la EC2, `sicna.sh` los escribe en `/opt/sicna/env/back.env`
  (`0600`). Las réplicas **no** reciben las contraseñas de administrador. Esas solo se pasan al
  contenedor efímero de migración o de restauración.
- **PostgreSQL**: `sicna_owner` (usuario maestro de RDS) es el dueño del esquema y aplica las
  migraciones. Antes se crea el rol `sicna_app`, que es el que usa la app, porque `init.sql` solo
  le da permisos si ya existe.
- **HIS en solo lectura (Principio I)**: el usuario maestro de SQL Server solo restaura
  BDHIS_PRUEBA y crea `sicna_his_ro`, que queda solo en `db_datareader`. Se verifica que no pueda
  insertar, actualizar, borrar, crear ni ejecutar.

## 1. Lo que tienes que hacer tú (una sola vez)

1. **Cuenta y MFA del usuario raíz**: entra a la consola con el usuario raíz → menú de la cuenta →
   *Security credentials* → *Assign MFA device* (app autenticadora). Después de este paso no vuelvas
   a usar el usuario raíz para el día a día.
2. **Presupuesto de gasto cero**: *Billing and Cost Management* → *Budgets* → *Create budget* →
   plantilla **Zero spend budget** con tu correo. También puedes crear uno de US$ 20 o US$ 50 para
   que te avise antes de gastar los créditos.
3. **Usuario IAM `sicna-deploy`**: *IAM* → *Users* → *Create user* `sicna-deploy` (sin acceso a la
   consola) → *Attach policies directly* → `AdministratorAccess` (es una cuenta de demo; puedes
   quitarla al terminar) → crear. Luego abre el usuario → *Security credentials* → *Create access key*
   → *Command Line Interface (CLI)* → guarda el *Access key ID* y la *Secret access key*.
4. **CLI de AWS v2**: instala <https://awscli.amazonaws.com/AWSCLIV2.msi>, abre una terminal nueva y:
   ```powershell
   aws configure
   # AWS Access Key ID:     (la de sicna-deploy)
   # AWS Secret Access Key: (la de sicna-deploy)
   # Default region name:   us-east-2
   # Default output format: json
   aws sts get-caller-identity     # debe mostrar ...:user/sicna-deploy
   ```
5. Ten abiertos **Docker Desktop** (motor Linux) y el **SQL Server local** que tiene BDHIS_PRUEBA (la
   instancia por defecto `MSSQLSERVER`, `-S .`), con `sqlcmd` y tu usuario de Windows como sysadmin.

## 2. Desplegar

```powershell
cd "srs-back\deploy\aws\scripts"
powershell -ExecutionPolicy Bypass -File .\desplegar.ps1
```

El script verifica los requisitos, muestra los recursos y el costo, y **pregunta S/N**. Luego genera
los secretos, construye y sube las imágenes, crea la pila (20-40 min la primera vez), migra, corre
`scripts.seed --no-demo`, restaura BDHIS_PRUEBA, crea el login de solo lectura y hace la prueba de
humo: espera a que los N destinos del grupo `api` estén sanos, `GET /api` 200 (4 peticiones por
réplica) viendo **todas** las `X-Instance: backend-1..backend-N`, `/login` 200 y el ALB directo
bloqueado. Al final muestra la URL `https://dxxxx.cloudfront.net`.

Se puede volver a ejecutar para publicar una versión nueva: construye imágenes con otro tag,
actualiza la pila y reinicia los contenedores. **No rota los secretos**: `AUDIT_CHAIN_KEY` nunca
debe cambiar.

Opciones: `-OmitirHis` (no restaura el HIS), `-RehacerRespaldoHis` (vuelve a generar y subir el `.bak`),
`-OmitirImagenes` (reutiliza las imágenes actuales), `-InstanciaSqlLocal '.\GER'`,
`-TipoInstanciaApp` (por defecto `m7i-flex.large`) y `-ReplicasBackend` (por defecto `4`); ver **Escalado**.
`-SoloPlan` muestra el plan, qué cambia respecto de la pila actual (si la EC2 se reemplaza) y el costo, sin
crear nada.

### Contraseñas iniciales

El seed de producción genera contraseñas aleatorias. `sicna.sh sembrar` las guarda en SSM y borra
el archivo temporal del contenedor:

```powershell
aws ssm get-parameter --name /sicna/usuarios/admin --with-decryption --query Parameter.Value --output text --region us-east-2
aws ssm get-parameter --name /sicna/usuarios/coordinador --with-decryption --query Parameter.Value --output text --region us-east-2
aws ssm get-parameter --name /sicna/usuarios/usuario --with-decryption --query Parameter.Value --output text --region us-east-2
```

`admin` y `coordinador` deben configurar MFA (app autenticadora) en el primer ingreso.

## 3. Costos estimados (us-east-2, on-demand, encendido 24/7)

| Recurso | USD/mes aprox. | Apagado (`apagar.ps1`) |
|---|---:|---:|
| 3 x EC2 t3.small (2 vCPU, 2 GB c/u; por defecto) | 45,55 | 0 |
| 3 x EBS gp3 20 GB | 4,80 | 4,80 |
| ElastiCache Redis cache.t4g.micro (no se puede detener) | 11,68 | 11,68 |
| RDS PostgreSQL db.t4g.micro + 20 GB gp3 | 14,00 | 2,30 |
| Réplica de lectura de PostgreSQL db.t4g.micro + 20 GB gp3 (opcional) | 14,00 | 14,00 |
| RDS SQL Server Express db.t3.micro + 20 GB gp3 | ~19,00 | 2,30 |
| Application Load Balancer (hora + LCU mínimas) | ~18,00 | ~16,50 |
| IPv4 públicas (3 EC2 + 2 del ALB, US$ 0,005/h c/u) | 18,25 | 7,30 |
| CloudFront (capa gratuita: 1 TB, 10 M solicitudes) | 0 | 0 |
| ECR (~1 GB), S3, SSM estándar, CloudWatch | ~0,50 | ~0,50 |
| **Total** | **~US$ 146** (~US$ 4,85/día) | **~US$ 71** (~US$ 2,35/día) |

**Réplica de lectura** (activada por defecto): los listados y estadísticas leen de `sicna-pg-lectura` (`DB_READ_HOST`). Con réplica, RDS no permite detener PostgreSQL, así que `apagar.ps1` deja encendidas la principal y la réplica. Sin ella (`desplegar.ps1 -SinReplica`): ~US$ 132 al mes y ~US$ 45 apagado. Si el plan gratuito rechaza la réplica al crear la pila, la creación falla completa: repítela con `-SinReplica`.

**Disco:** las dos RDS crecen solas de 20 GB hasta 100 GB (`MaxAllocatedStorage`); solo se cobra lo asignado.

Por defecto cada EC2 corre **un solo backend** (`ReplicasBackend=1`, 2 procesos de uvicorn). Para la prueba
de carga se puede subir a `-TipoInstanciaApp m7i-flex.large -ReplicasBackend 4` (12 réplicas, ~US$ 296 al mes).
Con `-CantidadServidores 2` se quita app-c. Con US$ 140 de créditos la configuración por defecto alcanza
para **~1 mes** encendida 24/7: apágala (o bórrala) cuando no se use.
Los precios son aproximados: confírmalos en <https://calculator.aws/>. El precio por hora de
SQL Server Express y el de las RDS no se pudieron leer de las páginas de precios (son dinámicas).
`estado.ps1` muestra el gasto real del mes (Cost Explorer cobra US$ 0,01 por consulta).

## 3b. Escalado (tipo de EC2 y réplicas del backend)

Dos parámetros de la plantilla, que `desplegar.ps1` pasa con los mismos nombres:

| Parámetro | Por defecto | Valores | Qué cambia |
|---|---|---|---|
| `TipoInstanciaApp` | `m7i-flex.large` (2 vCPU, 8 GB) | `t3.micro`, `t3.small`, `t8i.micro`, `t8i.small`, `c7i-flex.large`, `m7i-flex.large` | tipo de la EC2. Solo tipos x86_64 que el plan gratuito deja lanzar en us-east-2 (`aws ec2 describe-instance-types --filters Name=free-tier-eligible,Values=true`). `CreditSpecification: standard` se aplica solo a los t3/t8i (condición `EsInstanciaRafaga`); las *flex* no usan créditos (40 % de CPU base con picos al 100 %). |
| `ReplicasBackend` | `4` | `2`-`6` (t3/t8i: máx. 2; c7i-flex.large: máx. 4) | destinos `8001..800N` del grupo `api` del ALB, regla del grupo de seguridad ALB → EC2 y `/sicna/config/replicas-backend` |

Cómo llega N a la EC2: CloudFormation escribe `/sicna/config/replicas-backend`; `sicna.sh preparar`
lo lee y genera `compose.env` con `COMPOSE_PROFILES=rN` (`backend-3..6` están en perfiles acumulativos
`r3..r6`), `API_UPSTREAMS` (lista de `api-lb`), el pool de PostgreSQL y los límites de memoria según
la RAM. `arrancar` borra las réplicas que sobran si N baja.

Dimensionamiento (lo calcula `sicna.sh`, se ve en la salida de `preparar`):

- **1 proceso de uvicorn por réplica** (`WEB_CONCURRENCY=1`). m7i-flex.large tiene 2 vCPU (1 núcleo con
  hyperthreading): 4 réplicas = 4 procesos de Python + Next.js sobre 2 vCPU, ya 2x sobresuscrito, lo
  justo para solapar las esperas de I/O con las RDS. Más procesos no agregan CPU y sí memoria y conexiones.
- **Pool de PostgreSQL** `DB_POOL_MAX_SIZE = min(15, 60 / (N × procesos))`: 2 y 4 réplicas → 15 (30 o 60
  conexiones), 5 → 12, 6 → 10. A eso se suma 1 conexión por proceso para el lock del líder
  (`leader.py`), las migraciones o el seed (`compose run`) y las internas de RDS. db.t4g.micro admite
  ~85-110 (`DBInstanceClassMemory/9531392`, menos 3 reservadas): 64 de 4 réplicas deja margen.
- **SQL Server (HIS)**: `sqlserver.py` guarda hasta 5 conexiones ociosas por proceso y abre una por
  hilo de `asyncio.to_thread` (≤ 6 hilos con 2 vCPU): 4 réplicas ≈ 20-24 conexiones como máximo.
  SQL Server Express no limita conexiones de forma práctica (32 767); lo que limita es su CPU y su RAM
  (1 GB en db.t3.micro), así que con mucha carga en `/his/stats` el cuello sigue siendo la RDS del HIS.
- **Memoria** (≥ 3,5 GB de RAM): frontend 768 MB, api-lb 128 MB y cada réplica `min(768, (RAM − 2,2 GB)/N)`
  MB. En m7i-flex.large: 4 × 768 + 896 ≈ 4 GB de topes, ~3,5 GB libres para el SO, el page cache y los
  contenedores efímeros. En t3.*/t8i.*: los valores de siempre (320/384/64 MB + 2 GB de swap).
- **Tareas de fondo**: las corre un solo proceso de todas las réplicas, el que gana el advisory lock de
  PostgreSQL (`src/core/db/leader.py`); no hay que marcar ninguna réplica. Ese proceso (suele ser
  `backend-1`, el primero en arrancar) atiende algo más lento durante el sellado/verificación de auditoría.

**Cambiar `TipoInstanciaApp` reemplaza la EC2** (cambia la plantilla de lanzamiento y el tipo):
CloudFormation crea una instancia nueva, mueve los destinos del ALB y borra la vieja. Las RDS, SSM,
ECR, S3, el ALB y CloudFront (misma URL) no cambian. El user-data de la instancia nueva instala Docker
y `desplegar.ps1` repite `preparar → migrar → arrancar → sembrar` (idempotentes: el seed no regenera
contraseñas existentes). **Lo único que se pierde es el volumen `evidencias`** (adjuntos de reclamos):
aceptable en la demo. La API no responde ~10-15 min (desde el cambio de destinos hasta el paso 7).
Cambiar solo `ReplicasBackend` no reemplaza la EC2.

```powershell
.\desplegar.ps1 -OmitirHis -OmitirImagenes -SoloPlan                       # plan: m7i-flex.large, 4 réplicas
.\desplegar.ps1 -OmitirHis -OmitirImagenes -Confirmado                     # aplicar
# Volver a la configuración mínima (t3.micro, 2 réplicas; vuelve a reemplazar la EC2):
.\desplegar.ps1 -OmitirHis -OmitirImagenes -TipoInstanciaApp t3.micro -ReplicasBackend 2 -Confirmado
```

`-OmitirHis` no restaura otra vez BDHIS_PRUEBA (sigue en la RDS); `-OmitirImagenes` reutiliza las
imágenes de ECR, así la instancia nueva arranca sola con los archivos de `deploy/`, que el script sube a S3
antes de actualizar la pila.

## 4. Operación

| Acción | Comando |
|---|---|
| Ver estado, salud de los destinos y costo del mes | `.\estado.ps1` (`-SinCosto` para no consultar Cost Explorer) |
| Apagar EC2 + RDS (se conservan los datos) | `.\apagar.ps1` |
| Encender | `.\encender.ps1` |
| Borrar todo (pila, bucket, imágenes, `/sicna/*`) | `.\borrar.ps1` (pide escribir `sicna`) |
| Consola en la EC2 (sin SSH) | `aws ssm start-session --target <IdInstancia>` (requiere el *Session Manager plugin*) |
| Logs del backend | en la sesión: `sudo docker compose -f /opt/sicna/app/docker-compose.ec2.yml --env-file /opt/sicna/env/compose.env logs -f backend-1` |

Mientras está apagado **se sigue cobrando** el ALB, sus IPv4 y los discos (~US$ 1 por día). AWS
**vuelve a encender sola una RDS detenida a los 7 días**. Si no vas a usar SICNA por un tiempo,
bórralo con `borrar.ps1` y vuelve a desplegarlo cuando lo necesites. Las RDS se borran **sin
snapshot final**, así que los datos de SICNA se pierden; BDHIS_PRUEBA se vuelve a restaurar desde tu PC.

## 5. Simulación local (sin AWS)

```powershell
cd "srs-back\deploy\aws\local"
powershell -ExecutionPolicy Bypass -File .\simular.ps1            # queda encendido en https://localhost:8443
powershell -ExecutionPolicy Bypass -File .\simular.ps1 -Bajar     # apagar y borrar
```

Levanta la misma topología: `borde` (Caddy con TLS interno) hace de CloudFront + ALB; `api-lb` usa el
**mismo** `Caddyfile.api-lb`; PostgreSQL nuevo con TLS; el HIS es tu BDHIS_PRUEBA local leída con
`sicna_his_ro` (lo crea el script con autenticación de Windows). Corre con `APP_ENV=production`.
Las cookies `__Host-`/`Secure` funcionan porque el borde sirve HTTPS. El navegador muestra una
advertencia de certificado la primera vez, porque la CA es interna de Caddy. Los secretos y
contraseñas quedan en `local\.secretos\`, que está ignorada por git.

## 6. Solución de problemas

| Síntoma | Causa probable / solución |
|---|---|
| `desplegar.ps1`: "no tiene credenciales válidas" | Ejecuta `aws configure` (región `us-east-2`) con la access key de `sicna-deploy`. |
| La pila falla en `RdsSqlServer` por la clase o el cifrado | El script consulta las opciones, pero si RDS rechaza la combinación, prueba con `ClaseRdsSqlServer=db.t3.small` o `CifrarSqlServer=false` (parámetros de la plantilla). |
| La pila falla en `RdsSqlServer` o en el grupo de opciones por la versión | El `.bak` de SQL Server 2025 (17.00) solo se restaura en 17.00. Revisa `aws rds describe-db-engine-versions --engine sqlserver-ex`. |
| "Your account is not authorized / Free plan" | El plan gratuito limita algunos servicios. Pasa la cuenta al plan de pago (conservas los créditos) en *Billing* → *Free plan*. |
| CloudFront responde 403 "Acceso directo no permitido" | El secreto de origen no coincide: vuelve a ejecutar `desplegar.ps1` (actualiza la pila con `/sicna/origin-secret`). |
| CloudFront 502/504 | Los destinos no están sanos: `.\estado.ps1`; dentro de la EC2, `bash /opt/sicna/app/bin/sicna.sh estado`. |
| Error al iniciar sesión o "Server action not found / Invalid origin" | Revisa que la política de origen de CloudFront sea AllViewerAndCloudFrontHeaders-2022-06 (`Host` del navegador). |
| Todos los usuarios comparten la misma IP en la auditoría o el rate limit | Revisa `CLIENT_IP_HEADER` (frontend y backend) y que `TRUSTED_PROXIES` incluya el CIDR de la VPC y `172.28.0.0/24`. |
| `sembrar` dice que los usuarios ya existían | Es normal en una segunda corrida: las contraseñas siguen en `/sicna/usuarios/*`. |
| La restauración del HIS falla | Mira el `task_info` que muestra el script. La base no debe existir: para repetir, bórrala con el usuario maestro (`EXEC msdb.dbo.rds_drop_database N'BDHIS_PRUEBA'`). |
| Los endpoints de HIS responden 503 | El *circuit breaker* espera 30 s; comprueba el login con `bash /opt/sicna/app/bin/sicna.sh his-login`. |
| Memoria insuficiente en la t3.micro | Hay 2 GB de swap; si no alcanza, usa `-TipoInstanciaApp t3.small` (solo 2 réplicas) o `m7i-flex.large`. |
| `desplegar.ps1` no ve todas las `X-Instance` | Algún destino del grupo `api` no está sano: `.\estado.ps1` (puertos 8001..800N) y en la EC2 `sicna.sh estado`. |
| `sicna.sh`: "N replicas no caben en ... MB de RAM" | Bajaste el tipo de EC2 sin bajar `-ReplicasBackend`: usa 2 réplicas con t3.*/t8i.*. |

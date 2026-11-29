# Despliegue de SICNA en AWS (CloudFormation, us-east-1)

Despliegue económico de demostración para una cuenta nueva con el **plan gratuito de AWS** (US$ 100 de
créditos). Todo se crea con una sola pila de CloudFormation (`sicna`) y se opera con scripts de
PowerShell desde Windows. **Ningún script se ejecuta contra AWS sin preguntarte antes (S/N).**

```
deploy/aws/
├── cloudformation/sicna.yaml          plantilla (red, EC2, ALB, CloudFront, RDS, S3, ECR, IAM)
├── compose/                           lo que corre en la EC2 (se sube a s3://<bucket>/deploy/)
│   ├── docker-compose.ec2.yml         frontend + backend-1 + backend-2 + api-lb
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
 ┌──────────────────────▼──────────────────────────────────────────────┐
 │ ALB público (2 subredes públicas)   sin cabecera secreta -> 403       │
 │   /api, /api/*  -> grupo "api": EC2:8001 (backend-1), EC2:8002 (backend-2)  GET /api = 200
 │   resto         -> grupo "frontend": EC2:3000                         GET / = 200-399
 │                                                                      │
 │  Subred pública A: EC2 t3.micro (AL2023, Docker Compose, swap 2 GB, sin SSH -> SSM)
 │  ┌──────────────────────────────────────────────────────────────┐   │
 │  │ frontend :3000 ──server actions──> api-lb (Caddy, 172.28.0.10:8080)│
 │  │                                     round robin + health check   │
 │  │                            ┌────────────┴────────────┐           │
 │  │                      backend-1 :8001          backend-2 :8002     │
 │  │                      (INSTANCE_ID)            (INSTANCE_ID)       │
 │  │                            └── volumen "evidencias" (UPLOAD_DIR) ─┘
 │  └──────────────┬───────────────────────────────┬───────────────┘   │
 │  Subredes privadas (sin salida a Internet, sin NAT)                   │
 │   RDS PostgreSQL db.t4g.micro (sicna)      RDS SQL Server Express db.t3.micro
 │   TLS obligatorio, solo desde la EC2       BDHIS_PRUEBA, login sicna_his_ro (db_datareader)
 └─────────────────────────────────────────────────────────────────────┘
   S3 sicna-respaldos-<cuenta>: his/BDHIS_PRUEBA.bak (RDS lo lee vía SQLSERVER_BACKUP_RESTORE) y deploy/
   ECR sicna-back / sicna-front (se conservan las 3 últimas imágenes)
   SSM Parameter Store /sicna/* (SecureString): secretos y contraseñas iniciales
```

### Decisiones

- **Sin NAT Gateway** (~US$ 33/mes): la EC2 está en una subred pública con IP pública (ECR, SSM y
  GitHub por Internet) y su grupo de seguridad solo admite al ALB; las RDS están en subredes
  privadas que no tienen salida porque no la necesitan.
- **Frontend → backend balanceado**: el ALB balancea lo que entra por `/api/*`, pero el frontend
  llama al backend desde el servidor (server actions). Para que esas llamadas también se repartan
  entre las dos réplicas, sin salir de la EC2 ni pagar tráfico, hay un contenedor `api-lb` (Caddy)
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
   # Default region name:   us-east-1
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
humo: `GET /api` 200 alternando `X-Instance: backend-1/backend-2`, `/login` 200 y el ALB directo
bloqueado. Al final muestra la URL `https://dxxxx.cloudfront.net`.

Se puede volver a ejecutar para publicar una versión nueva: construye imágenes con otro tag,
actualiza la pila y reinicia los contenedores. **No rota los secretos**: `AUDIT_CHAIN_KEY` nunca
debe cambiar.

Opciones: `-OmitirHis` (no restaura el HIS), `-RehacerRespaldoHis` (vuelve a generar y subir el `.bak`),
`-OmitirImagenes` (reutiliza las imágenes actuales), `-InstanciaSqlLocal '.\GER'`.

### Contraseñas iniciales

El seed de producción genera contraseñas aleatorias. `sicna.sh sembrar` las guarda en SSM y borra
el archivo temporal del contenedor:

```powershell
aws ssm get-parameter --name /sicna/usuarios/admin --with-decryption --query Parameter.Value --output text --region us-east-1
aws ssm get-parameter --name /sicna/usuarios/coordinador --with-decryption --query Parameter.Value --output text --region us-east-1
aws ssm get-parameter --name /sicna/usuarios/usuario --with-decryption --query Parameter.Value --output text --region us-east-1
```

`admin` y `coordinador` deben configurar MFA (app autenticadora) en el primer ingreso.

## 3. Costos estimados (us-east-1, on-demand, encendido 24/7)

| Recurso | USD/mes aprox. | Apagado (`apagar.ps1`) |
|---|---:|---:|
| EC2 t3.micro (CPU *standard*, sin cargos extra) | 7,59 | 0 |
| EBS gp3 20 GB | 1,60 | 1,60 |
| RDS PostgreSQL db.t4g.micro + 20 GB gp3 | 14,00 | 2,30 |
| RDS SQL Server Express db.t3.micro + 20 GB gp3 | ~19,00 | 2,30 |
| Application Load Balancer (hora + LCU mínimas) | ~18,00 | ~16,50 |
| IPv4 públicas (EC2 + 2 del ALB, US$ 0,005/h c/u) | 10,95 | 7,30 |
| CloudFront (capa gratuita: 1 TB, 10 M solicitudes) | 0 | 0 |
| ECR (~1 GB), S3, SSM estándar, CloudWatch | ~0,50 | ~0,50 |
| **Total** | **~US$ 72** | **~US$ 30** |

Con US$ 100 de créditos alcanza para ~5-6 semanas encendido 24/7, o bastante más si apagas cuando no
lo usas. Los precios son aproximados: confírmalos en <https://calculator.aws/>. El precio por hora de
SQL Server Express y el de las RDS no se pudieron leer de las páginas de precios (son dinámicas).
`estado.ps1` muestra el gasto real del mes (Cost Explorer cobra US$ 0,01 por consulta).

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
| `desplegar.ps1`: "no tiene credenciales válidas" | Ejecuta `aws configure` (región `us-east-1`) con la access key de `sicna-deploy`. |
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
| Memoria insuficiente en la t3.micro | Hay 2 GB de swap; si no alcanza, usa `TipoInstancia=t3.small` (fuera de la capa gratuita). |

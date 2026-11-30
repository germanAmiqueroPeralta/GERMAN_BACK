# Despliegue de SICNA en Amazon Lightsail (us-east-1)

Despliegue de demostración para la cuenta nueva con **plan gratuito** (US$ 100 de créditos). Esa cuenta
tiene una política de control de servicios (SCP) que **bloquea** CloudFormation, EC2, ELB, RDS, ECR, SSM,
Lambda y DynamoDB, así que no se puede usar el despliegue de `../aws/`. Ese despliegue se conserva como
alternativa para una cuenta estándar. **Lightsail sí está permitido.** No hace falta activar las
funciones avanzadas: activarlas elimina el límite de gasto y no se puede deshacer.

Todo se crea y se borra con scripts de PowerShell (5.1 o superior) y la CLI de AWS v2. **Ningún script
crea nada sin el parámetro `-Confirmado`**, y no hay preguntas interactivas.

```
deploy/lightsail/
├── compose/                              lo que corre en la instancia (/opt/sicna/app)
│   ├── docker-compose.lightsail.yml      borde, frontend, backend-1, backend-2, api-lb, sqlserver
│   ├── Caddyfile.borde                   única entrada :80 (403 a quien no sea CloudFront, IP real del cliente)
│   ├── Caddyfile.api-lb                  balanceador interno frontend -> backends (igual al de AWS)
│   ├── bin/sicna.sh                      preparar | sqlserver | migrar | arrancar | sembrar | his-restaurar | his-login | his-verificar | estado
│   └── tools/mssql_restaurar.py          RESTORE ... WITH MOVE en el contenedor + prueba de escritura rechazada
│      (+ ../aws/compose/tools/pg_bootstrap.py y mssql_admin.py, que se copian tal cual)
├── scripts/                              comunes, desplegar, estado, apagar, encender, borrar (.ps1)
├── local/                                simulación en tu PC (simular.ps1 + docker-compose.simulacion.yml + Caddyfile.cdn)
└── .secretos/                            (se crea al desplegar; ignorada por git) secretos, llave SSH, contraseñas
```

## Arquitectura

```
                    Navegador (HTTPS)
                           │
       ┌───────────────────▼───────────────────────┐
       │ Distribución Lightsail sicna-cdn (CloudFront)   https://xxxx.cloudfront.net
       │ sin caché (dont-cache) salvo /_next/static/*; reenvía TODAS las cabeceras
       │ (Host, Origin, RSC/Next-Action), cookies y query strings; agrega la IP del
       │ visitante al final de X-Forwarded-For
       └───────────────────┬───────────────────────┘
                           │ HTTP :80 (origen = instancia con IP estática sicna-ip)
 ┌─────────────────────────▼──────────────────────────────────────────────────────┐
 │ Instancia sicna-app  Ubuntu 24.04, medium_3_0 (4 GB + 2 GB swap), solo IPv4    │
 │ Firewall: 80 abierto, 22 solo desde tu IP /32, 443 cerrado                       │
 │                                                                                │
 │  borde (Caddy :80)  403 si el par TCP no es CloudFront (CLOUDFRONT_ORIGIN_FACING)│
 │    │  /api, /api/* ─────────────► backend-1 / backend-2 (round robin, X-Instance)│
 │    └─ resto ──► frontend (Next) ──server actions──► api-lb (Caddy) ──► backend-1│
 │                                                                   └──► backend-2│
 │  backend-1 / backend-2 (WEB_CONCURRENCY=1, volumen "evidencias" compartido)     │
 │    ├──► sqlserver: SQL Server 2025 Express (2 GB), BDHIS_PRUEBA, login         │
 │    │    sicna_his_ro (solo db_datareader). Volumen mssql-datos. Sin puerto      │
 │    │    publicado.                                                             │
 │    └──────────────┐   Red de Docker fija 172.28.0.0/24                          │
 └───────────────────┼────────────────────────────────────────────────────────────┘
                     │ TLS (DB_SSLMODE=require), red privada de Lightsail
          ┌──────────▼──────────────────────┐
          │ PostgreSQL administrado sicna-pg │ postgres_18, micro_2_0, NO público
          │ sicna_owner (dueño del esquema) + sicna_app (la app) │
          └──────────────────────────────────┘
```

### Decisiones

- **Blueprint Ubuntu 24.04** (`ubuntu_24_04`): Docker y el plugin de Compose v2 se instalan con
  paquetes oficiales de Ubuntu (`apt-get install docker.io docker-compose-v2`), sin scripts de terceros.
  En Amazon Linux 2023 el plugin de Compose no está en los repositorios y habría que bajar el binario a
  mano. La imagen de SQL Server 2025 también es Ubuntu 24.04. La instancia se crea **solo con IPv4**.
- **Distribución** (`create-distribution`): el origen es la instancia, con `protocolPolicy=http-only`
  (no hay certificado en el origen porque no hay dominio propio). El comportamiento por defecto es
  `dont-cache` y `/_next/static/*` es `cache`. `forwardedHeaders=all`, `forwardedCookies=all`,
  `forwardedQueryStrings=true`, todos los métodos (`GET,…,POST,DELETE`) y TLS mínimo `TLSv1.2_2021`.
  - Se reenvían **todas** las cabeceras porque la lista permitida de Lightsail solo admite cabeceras
    fijas (`Host`, `Origin`, `Accept`…) y Next necesita además `RSC`, `Next-Action`,
    `Next-Router-State-Tree`. Con `all`, CloudFront exige `minimumTTL=0` y en la práctica tampoco
    guarda en caché `/_next/static/*`. Es inofensivo: son archivos con hash y pocos usuarios.
  - **Host y server actions**: Next 16 rechaza una server action si el host de `Origin` no coincide con
    `X-Forwarded-Host` o `Host`. La documentación de Lightsail no deja claro qué cabeceras llegan en
    las rutas `dont-cache`. Por eso el borde **fija** `X-Forwarded-Host` con el dominio de la
    distribución (`SICNA_HOST_PUBLICO`, que se conoce al crearla) y así funciona aunque CloudFront
    cambie el `Host`.
  - HTTP → HTTPS: según la FAQ de Lightsail, la distribución redirige HTTP a HTTPS. Como respaldo, si
    llega `CloudFront-Forwarded-Proto: http`, el borde responde 308 a `https://<dominio>`. La prueba de
    humo lo verifica.
- **IP real del cliente** (rate limit de login y auditoría):
  - El borde solo confía en los rangos **CLOUDFRONT_ORIGIN_FACING** de
    `https://ip-ranges.amazonaws.com/ip-ranges.json`. Hoy son 52 IPv4 y 37 IPv6, y se descargan en
    cada despliegue (si esa lista falla se usa `list-cloudfront-ips`). Con ellos se generan
    `rangos/proxies-confiables.caddy` (`trusted_proxies static …`) y `rangos/solo-cloudfront.caddy`
    (matcher `@no_cloudfront`).
  - `client_ip_headers X-Forwarded-For` + `trusted_proxies_strict`: el borde lee la cabecera **de
    derecha a izquierda**. CloudFront agrega la IP del visitante al final, así que un
    `X-Forwarded-For` falso enviado por el navegador queda a la izquierda y se ignora.
  - El borde envía aguas arriba `X-Forwarded-For: {client_ip}`, con **un solo valor**.
    - El frontend usa `CLIENT_IP_HEADER` vacío y toma la última entrada.
    - El backend usa `TRUSTED_PROXIES=127.0.0.1,::1,172.28.0.0/24`, la subred fija de Compose donde
      están el borde y `api-lb`.
  - **FR-021**: un par TCP que no sea de CloudFront (ni `127.0.0.1`, que es el health check del
    contenedor) recibe **403 «Acceso directo no permitido»**.
- **Sin ECR ni SSM**:
  - Las imágenes se construyen en tu PC (`docker build --platform linux/amd64`), se empaquetan con
    `docker save` + gzip y viajan por **scp**. Con el almacén containerd de Docker Desktop las capas ya
    salen comprimidas: en la simulación el backend ocupó ~70 MB. En la instancia se cargan con
    `gunzip | docker load` y el archivo se borra.
  - Caddy y SQL Server se bajan de Docker Hub / MCR fijados por digest.
  - No se usa S3: scp es suficiente para ~300 MB y no deja un bucket que borrar.
- **Secretos**:
  - `desplegar.ps1` genera JWT_SECRET, AUDIT_CHAIN_KEY, MFA_ENCRYPTION_KEY y las contraseñas de
    `sicna_owner`, `sicna_app`, `sa` y `sicna_his_ro`. Quedan **solo** en `.secretos\secretos.env`,
    una carpeta sin herencia de permisos, solo para tu usuario. Nunca se rotan solos:
    `AUDIT_CHAIN_KEY` no puede cambiar.
  - A la instancia viajan por scp a una carpeta `0700` y se instalan como `/opt/sicna/env/*.env`
    (`0600`, root):
    - `back.env`: lo leen las réplicas.
    - `compose.env`: imágenes y dominio.
    - `mssql.env`: solo para `sqlserver` y las tareas de administrador.
    - `admin.env`: solo para la migración.
  - La contraseña maestra de la base va a la API por `--cli-input-json file://` (archivo temporal que
    se sobrescribe y se borra), nunca en la línea de comandos. La CLI recibe los scripts por la
    entrada estándar de `ssh` (`bash -s`).
- **Llave SSH**:
  - `aws lightsail create-key-pair` la crea y la privada queda en `.secretos\sicna-llave.pem`, con
    lectura solo para tu usuario. Lightsail no la vuelve a entregar.
  - `known_hosts` va en `%USERPROFILE%\.ssh\sicna_lightsail_known_hosts` porque la ruta del
    proyecto tiene espacios.
- **PostgreSQL**: `sicna_owner` es el usuario maestro y dueño del esquema. `pg_bootstrap.py` (el mismo
  de AWS) crea `sicna_app` **antes** de `scripts/migrate.py`. Después se ejecuta
  `python -m scripts.seed --no-demo`. Las contraseñas generadas pasan a `.secretos\usuarios.txt` y se
  borran del contenedor y de la instancia.
- **HIS en solo lectura (Principio I)**:
  - Se hace un respaldo `COPY_ONLY` nuevo de BDHIS_PRUEBA (SQL Server local, `sqlcmd -E`) y se copia
    por scp.
  - `mssql_restaurar.py` hace `RESTORE … WITH MOVE`. Después `mssql_admin.py login-lectura` (el de
    AWS) crea `sicna_his_ro`, que queda solo en `db_datareader`.
  - `verificar-lectura` **intenta** `CREATE TABLE`, `DELETE TOP (0)` y `UPDATE TOP (0)` y exige que
    SQL Server los rechace.
  - El `.bak` se borra de tu PC y de la instancia.
  - SQL Server tiene `MSSQL_MEMORY_LIMIT_MB=1536` y `mem_limit: 2g`, porque el motor exige al menos
    2000 MB.

## 1. Requisitos (una sola vez)

1. **Usuario IAM `sicna-deploy`** con *access key* y `aws configure`: región `us-east-1`, salida `json`.
   La CLI v2 está en `C:\Program Files\Amazon\AWSCLIV2\aws.exe`. Los scripts la encuentran aunque no
   esté en el PATH.
2. **Presupuesto**: *Billing* → *Budgets* → *Zero spend budget* o uno de US$ 20 o US$ 50 con tu correo.
3. **Docker Desktop** (motor Linux) abierto. **OpenSSH** de Windows (`ssh.exe`, `scp.exe`) y `curl.exe`:
   vienen con Windows 10/11.
4. **SQL Server local** con BDHIS_PRUEBA (instancia por defecto `MSSQLSERVER`), `sqlcmd` y tu usuario
   de Windows como sysadmin. Si no, usa `-OmitirHis`.

## 2. Ver el plan y desplegar

```powershell
cd "srs-back\deploy\lightsail\scripts"
powershell -ExecutionPolicy Bypass -File .\desplegar.ps1 -SoloPlan      # NO crea nada: recursos y precios reales
powershell -ExecutionPolicy Bypass -File .\desplegar.ps1 -Confirmado    # crea / actualiza (30-50 min la primera vez)
```

Sin `-Confirmado`, el script muestra el plan y termina con código 2 sin crear nada. Con `-Confirmado`
hace, en este orden:

1. Secretos y llave.
2. Base `sicna-pg`, que es lo que más tarda.
3. Instancia `sicna-app`, con *user-data*: swap de 2 GB, Docker y Compose.
4. IP estática y firewall (22 solo a tu IP actual, detectada con `checkip.amazonaws.com`).
5. Distribución.
6. Imágenes y copia por scp.
7. `sicna.sh preparar`, `sqlserver`, `migrar`, `arrancar` y `sembrar`.
8. BDHIS_PRUEBA.

Al final espera a que la distribución esté `Deployed` y hace la **prueba de humo**:

- `GET /login` responde 200.
- `GET /api` ×12 responde 200 y alterna `X-Instance` entre `backend-1` y `backend-2`.
- Acceder directo a la IP estática responde **403**.
- HTTP de la distribución redirige a HTTPS.
- `sicna.sh his-verificar` lee como `sicna_his_ro` y se le rechaza la escritura.

Muestra la URL y la ruta de `.secretos\usuarios.txt`.

Es **idempotente**: lo que existe se reutiliza y los secretos no se rotan. Volver a ejecutarlo publica
imágenes nuevas con otro tag.

| Opción | Uso |
|---|---|
| `-BundleInstancia small_3_0` | otro tamaño (por defecto `medium_3_0`, 4 GB). Con 2 GB SQL Server no entra. |
| `-OmitirImagenes` | reutiliza las imágenes ya cargadas en la instancia |
| `-OmitirHis` / `-RehacerHis` | no restaura el HIS / lo vuelve a respaldar y restaurar (`WITH REPLACE`) |
| `-InstanciaSqlLocal '.\GER'` | otra instancia local de SQL Server |
| `-TimeoutMinutos 60` | espera máxima de la base y de la distribución |

`admin` y `coordinador` deben configurar MFA (app autenticadora) en su primer ingreso
(`APP_ENV=production`).

## 3. Costos (precios de la API de Lightsail, us-east-1, consultados el 2026-11-29)

| Recurso | Bundle | USD/mes | USD/día |
|---|---|---:|---:|
| Instancia `sicna-app` (4 GB, 2 vCPU, 80 GB SSD, 4 TB de transferencia, IPv4 incluida) | `medium_3_0` | 24,00 | 0,79 |
| PostgreSQL `sicna-pg` (1 GB, 40 GB) | `micro_2_0` | 15,00 | 0,49 |
| Distribución `sicna-cdn` (50 GB/mes) | `small_1_0` | 2,50 | 0,08 |
| IP estática asociada / par de llaves | - | 0 | 0 |
| **Total** | | **41,50** | **~1,36** |

Con US$ 100 alcanza para **~73 días** 24/7. `desplegar.ps1 -SoloPlan` vuelve a leer los precios reales.
Lightsail cobra por hora (precio mensual / 730 h). La transferencia por encima de la incluida se cobra
aparte. La página de precios menciona la capa gratuita de AWS, pero no promete gratuidad para estos
tres planes: **no la cuentes**.

## 4. Operación

| Acción | Comando |
|---|---|
| Estado, URL, contenedores, memoria y costo estimado del mes | `.\estado.ps1` (`-SinSsh`; `-CostoReal` consulta Cost Explorer, US$ 0,01, puede estar bloqueado) |
| Detener instancia y base | `.\apagar.ps1` |
| Encender (y actualizar el puerto 22 a tu IP actual) | `.\encender.ps1` |
| Borrar todo | `.\borrar.ps1` (lista) y `.\borrar.ps1 -Confirmado` (borra) |
| Consola en la instancia | `ssh -i .secretos\sicna-llave.pem ubuntu@<IP estática>` y luego `sudo bash /opt/sicna/app/bin/sicna.sh estado` |
| Logs | `sudo docker compose -f /opt/sicna/app/docker-compose.lightsail.yml --env-file /opt/sicna/env/compose.env logs -f backend-1` |

> **Apagar NO ahorra créditos.** La FAQ de Lightsail dice: *"Your Lightsail instances are charged only
> when they're in the running or stopped state"*. Una instancia detenida se cobra igual. Para la base
> administrada no encontramos texto oficial que diga que detenerla reduce el cobro, así que **asume que
> se sigue cobrando**. Además, Lightsail **vuelve a encender sola una base detenida a los 7 días**
> (`aws lightsail stop-relational-database help`). Detener solo sirve para cortar el acceso. **Para no
> gastar hay que borrar** (`borrar.ps1 -Confirmado`, ~10-20 min). Después se vuelve a desplegar con
> `desplegar.ps1 -Confirmado`.

`borrar.ps1 -Confirmado` borra:

- la distribución;
- la IP estática (una IP **sin asociar** cuesta US$ 0,005/h);
- la instancia;
- la base **sin snapshot final** (se pierden los datos de SICNA);
- el par de llaves.

Se conserva `.secretos\`. No se usa ningún bucket.

## 5. Simulación local (sin AWS)

```powershell
cd "srs-back\deploy\lightsail\local"
powershell -ExecutionPolicy Bypass -File .\simular.ps1 -BajarAlTerminar   # construye, prueba y borra todo
powershell -ExecutionPolicy Bypass -File .\simular.ps1                    # queda encendido en https://localhost:18443
powershell -ExecutionPolicy Bypass -File .\simular.ps1 -Bajar
```

Usa el **mismo** `docker-compose.lightsail.yml`, los mismos Caddyfiles y las mismas herramientas.

- `cdn` (Caddy) hace de la distribución: HTTPS con CA interna y agrega la IP del visitante al final de
  `X-Forwarded-For`. `postgres` (con TLS) reemplaza a `sicna-pg`.
- `sqlserver` es SQL Server 2025 Express con BDHIS_PRUEBA restaurada de un respaldo nuevo.
- El borde queda publicado en `127.0.0.1:18080`, que hace de acceso directo a la IP estática y debe
  responder 403.
- Prueba también:
  - `docker save` + gzip + `docker load`;
  - el seed;
  - MFA del admin y endpoints de HIS;
  - que se ignore un `X-Forwarded-For` falsificado;
  - que se rechace la escritura en HIS;
  - la memoria (`docker stats`).
- Puertos por defecto: 18443, 18088 y 18080.

## 6. Solución de problemas

| Síntoma | Causa probable / solución |
|---|---|
| `desplegar.ps1` termina con código 2 | Falta `-Confirmado`: no se creó nada. |
| "no tiene credenciales válidas" | `aws configure` con la access key de `sicna-deploy` y la región `us-east-1`. |
| `AccessDenied` en `lightsail …` | La SCP o la política IAM no permiten la operación: revisa *Organizations* → *Policies*. |
| "existe en Lightsail pero falta .secretos\sicna-llave.pem" | La privada solo se entrega al crearla: `borrar.ps1 -Confirmado` (o borra el par de llaves) y repite. |
| SSH no conecta / `Permission denied` | Cambió tu IP pública: `encender.ps1` actualiza la regla del puerto 22. La llave debe tener permiso solo para tu usuario. |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | Se recreó la instancia con la misma IP: borra `%USERPROFILE%\.ssh\sicna_lightsail_known_hosts`. |
| La distribución responde 502/504 | El borde no está sano o tarda: `estado.ps1` y `sicna.sh estado`. El tiempo de respuesta del origen es de 60 s. |
| La distribución responde 403 «Acceso directo no permitido» | Los rangos de CloudFront cambiaron: vuelve a ejecutar `desplegar.ps1 -Confirmado -OmitirImagenes -OmitirHis` (regenera `rangos/`). |
| "Invalid Server Actions request" / error al iniciar sesión | `SICNA_HOST_PUBLICO` en `/opt/sicna/env/compose.env` debe ser el dominio de la distribución; revisa que la distribución reenvíe todas las cabeceras. |
| Todos los usuarios con la misma IP en la auditoría | Revisa `rangos/proxies-confiables.caddy` y `TRUSTED_PROXIES` (`172.28.0.0/24`). |
| `sqlserver` no queda sano | Necesita ≥ 2 GB: no uses un bundle menor a `medium_3_0`. Revisa `docker compose logs sqlserver`. |
| `his-restaurar` dice que la base ya existe | Es normal (idempotente). Usa `-RehacerHis` para reemplazarla. |
| Endpoints de HIS 503 | El *circuit breaker* espera 30 s; revisa con `sudo bash /opt/sicna/app/bin/sicna.sh his-verificar`. |
| Poca memoria | `estado.ps1` muestra `docker stats` y `free -m`; hay 2 GB de swap. Si no alcanza, usa `-BundleInstancia large_3_0` (US$ 44). |

## 7. Riesgos residuales

- **Tramo CloudFront → instancia en HTTP plano** (no hay dominio propio ni certificado en el origen).
  Va por Internet entre CloudFront y la IP estática. Las cookies viajan en ese tramo aunque el
  navegador use HTTPS. Mitigación: el borde solo atiende rangos de CloudFront (403 al resto). La
  solución definitiva es un dominio propio con certificado en el origen (`https-only`).
- **Puerto 80 abierto a Internet en el firewall de Lightsail.** El filtro es el 403 del borde, no el
  firewall. Alguien puede gastar transferencia o CPU con peticiones directas, aunque recibe 403 sin
  llegar a la app. Los rangos se fijan **al desplegar**: si AWS agrega rangos nuevos, CloudFront
  podría recibir 403 desde esas IPs hasta volver a desplegar.
- **Cualquier distribución de CloudFront** (también la de otra persona) sale por los mismos rangos.
  Podría apuntar a la IP estática y su `X-Forwarded-For` sería confiable. Lightsail no permite una
  cabecera secreta de origen. Mitigación parcial: las server actions exigen `Origin` igual al dominio
  de `sicna-cdn`, así que otra distribución no puede hacer server actions con cookies del usuario.
  `/api` sí respondería.
- **Detalles de la distribución que no se pudieron verificar sin crearla**: qué cabeceras llegan
  exactamente en rutas `dont-cache` y la redirección HTTP → HTTPS. Ambas tienen respaldo en el borde
  (`X-Forwarded-For` y `X-Forwarded-Host` propios, 308) y se comprueban en la prueba de humo.
- **SSH (22) abierto a una IP /32**: si tu IP es compartida (CGNAT), otros clientes de tu proveedor
  podrían intentar conectarse. Solo se entra con la llave.
- **Una sola instancia**: no hay alta disponibilidad (las dos réplicas comparten máquina) y SQL Server
  Express comparte RAM con la app.
- **Base `micro_2_0`**: 1 GB de RAM y sin alta disponibilidad. Los respaldos automáticos son los de
  Lightsail (7 días). El borrado es **sin snapshot final**.
- **`.secretos\`**: si se pierde, no se puede recuperar `AUDIT_CHAIN_KEY`, y la cadena de auditoría
  existente deja de verificarse. Haz una copia cifrada si los datos importan.
- **Respaldo de BDHIS_PRUEBA**: son datos de prueba, pero tratarlos como sensibles (Principio VI). El
  `.bak` se borra al terminar, en la PC y en la instancia.

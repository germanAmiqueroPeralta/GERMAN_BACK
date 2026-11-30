# Resultados de las pruebas de escenarios de calidad

**Fecha:** 28/11/2026 · **Entorno:** laptop Intel Core Ultra 5 225U (14 hilos), 23 GB RAM, Windows 11.
Backend FastAPI (uvicorn), PostgreSQL 18 y SQL Server (BDHIS_PRUEBA) en la misma máquina.
k6 también corre ahí, así que compite por la CPU. Se midió **antes** y **después** de las mejoras de la sección siguiente.

## Resumen

| Escenario | Atributo | Herramienta | Resultado |
|---|---|---|---|
| S1 · El padre solo accede a sus hijos | Seguridad | Postman/Newman | ✅ Cumple (100 % de intentos rechazados) |
| S2 · El coordinador no administra la plataforma | Seguridad | Postman/Newman | ✅ Cumple (100 % rechazados con el permiso indicado) |
| S3 · Hasta 2 000 usuarios concurrentes | Rendimiento y escalabilidad | k6 | ⚠️ Parcial: tras las mejoras cumple hasta **1 000** usuarios en local (antes, 100). Con 2 000 en AWS (Linux) no cumple: p95 de 21,9 a 38,4 s y errores de 12 a 24 %; el límite son los recursos del plan gratuito (ver [S3 en AWS](#s3-en-aws-linux-2-000-usuarios-concurrentes)) |
| S4 · HIS-MINSA no responde | Disponibilidad | Postman/Newman | ✅ Cumple (tras las mejoras: 503 al instante, portal en ~15 ms) |
| S5 · Controles CRED válidos y sin duplicados | Integridad | Postman/Newman | ✅ Cumple (0 inválidos, 0 duplicados) |
| S6 · Todo cambio queda auditado | Trazabilidad | Postman/Newman | ✅ Cumple (autor, acción y valores; cadena íntegra) |
| S7 · Capas sin dependencias de framework ni BD | Mantenibilidad | pytest (CI) | ✅ Cumple, sin deuda técnica (se corrigió `his_territory_service.py`) |

Newman: **84 comprobaciones, 0 fallidas** (68 en S1/S2/S5/S6 y 16 en S4), antes y después de las mejoras.

## Mejoras implementadas tras la primera medición

| # | Mejora | Dónde | Efecto medido |
|---|---|---|---|
| 1 | Caché de permisos por usuario (30 s), que se vacía al cambiar roles, permisos o usuarios | `permission_user_has_service.py` | Una consulta de 4 JOIN menos por petición |
| 2 | Varios procesos: `WEB_CONCURRENCY=4` en el `Dockerfile`; pool de PostgreSQL configurable (`DB_POOL_MAX_SIZE=15` por proceso). Las tareas de fondo corren en **un solo** proceso gracias a un *advisory lock* de PostgreSQL | `Dockerfile`, `config.py`, `connection.py`, `core/db/leader.py`, `main.py` | Throughput de ~200 a ~630 req/s |
| 3 | *Circuit breaker* de HIS: tras un fallo de conexión, durante 30 s responde "no disponible" al instante | `core/db/sqlserver.py` | Consulta a HIS caído: de 5 s a 12 ms |
| 4 | El portal busca hijos nuevos en HIS como máximo cada 10 min por padre, en vez de en cada carga | `portal_overview_service.py` | Una consulta menos a SQL Server por cada `/portal` |
| 5 | El SQL de la sincronización de territorio pasó a un repositorio | `his_territory_repository.py` | Sin deuda técnica en la prueba de arquitectura. Verificado: sincronización real con 117 establecimientos y 0 cambios |

Las cubren 11 pruebas unitarias nuevas (`tests/unit/test_mejoras_rendimiento.py`); el total de pytest pasó de 411 a 422.

> **Advertencia:** con varios procesos, el límite de intentos de login y el *throttle* se cuentan por proceso.
> Con 4 procesos, el límite efectivo por IP es hasta 4 veces mayor. Para varios servidores conviene llevarlos a Redis.
> Un cambio en los permisos de un rol tarda hasta 30 s en llegar a los demás procesos. Bloquear o desactivar un usuario
> sigue siendo inmediato, porque revoca sus sesiones.

---

## S1 · Seguridad: el padre solo accede a sus hijos

| Elemento | Descripción |
|---|---|
| Fuente | Padre autenticado (`usuario`) |
| Estímulo | Pide el listado de usuarios, el padrón completo, la ficha de un niño ajeno, la auditoría; intenta crear un control CRED y reclamar por un niño que no es suyo |
| Respuesta | 403 en todos los casos; la respuesta no trae datos ni el nombre del otro niño; su portal no muestra niños ajenos |
| Medida | 100 % de intentos rechazados |
| Resultado | **6/6 intentos rechazados** y el portal no muestra al niño ajeno · Cumple |

## S2 · Seguridad: el coordinador no administra la plataforma

| Elemento | Descripción |
|---|---|
| Fuente | Coordinador autenticado |
| Estímulo | Crear un usuario, cambiar los permisos de su propio rol, bloquear un dispositivo, eliminar un usuario, sincronizar el territorio con HIS |
| Respuesta | 403 indicando el permiso que falta (`user.post`, `role.put`, `device.put`, `user.delete`, `region.post`) |
| Medida | 100 % de operaciones administrativas rechazadas |
| Resultado | **5/5 rechazadas** · Cumple |

## S3 · Rendimiento y escalabilidad: carga progresiva hasta 2 000 usuarios

70 % de los usuarios virtuales actúan como coordinador (padrón, catálogo, estadísticas CRED, controles de un niño)
y 30 % como padre (portal familiar y reclamos), con 1 a 3 s de pausa entre acciones. La carga sube por escalones
y se mantiene en cada uno. **Objetivo:** p95 < 2 s y errores < 1 %.

### Antes y después de las mejoras (p95 · errores)

| Usuarios concurrentes | Antes: 1 proceso | Después: 4 workers | Después: 4 instancias |
|---:|---:|---:|---:|
| 100 | ✅ 785 ms · 0 % | ✅ 21 ms · 0 % | ✅ 64 ms · 0 % |
| 250 | ❌ 6 854 ms · 0 % | ✅ 25 ms · 0 % | ✅ 559 ms · 0 % |
| 500 | ❌ 6 216 ms · 0,1 % | ✅ 70 ms · 0 % | ✅ 1 990 ms · 0 % |
| 1 000 | ❌ 11 157 ms · 0 % | ✅ **1 793 ms · 0 %** | ❌ 7 112 ms · 0 % |
| 1 500 | ❌ 20 080 ms · 3,1 % | ❌ 4 504 ms · 0 % | ❌ 15 008 ms · 0,4 % |
| 2 000 | ❌ 26 082 ms · 10,3 % | ⚠️ no válido (ver abajo) | ❌ 18 961 ms · 2,8 % |
| **Throughput máximo** | ~200 req/s | **~630 req/s** | ~305 req/s |

- **Antes:** un solo proceso de uvicorn, como estaba el `Dockerfile`.
- **4 workers:** `uvicorn --workers 4`, como queda ahora el `Dockerfile`.
- **4 instancias:** 4 servidores de un proceso; k6 reparte a los usuarios entre ellos como un balanceador.
  Demuestra el escalado horizontal: las sesiones están en PostgreSQL y sirven en cualquier instancia, y el
  *advisory lock* deja las tareas de fondo en una sola.

Detalle por escalón y por endpoint: `resultados/antes-1-proceso/`, `resultados/despues-4-workers/` y `resultados/despues-4-instancias/`.

**Análisis**

- **Las mejoras multiplicaron por 10 la carga que el sistema soporta dentro del objetivo:** de 100 a 1 000
  usuarios concurrentes, con 0 % de errores hasta 1 500.
- **Antes**, el cuello de botella era un solo proceso de Python (~200 req/s). Desde ~1 500 usuarios se agotaban las
  20 conexiones del pool y las peticiones fallaban con *"Error al validar la sesión"* (3 343 respuestas 500).
- **2 000 usuarios con 4 workers no se pudo medir en Windows.** Con varios workers, uvicorn usa `select()` en Windows,
  que admite unas 512 conexiones por proceso. Al superarlo, los procesos se caen
  (`ValueError: too many file descriptors in select()`; ver `resultados/despues-4-workers/error-select.txt`).
  En Linux, que es el destino del `Dockerfile`, uvicorn usa `epoll` y no tiene ese límite.
  La prueba se repitió en Linux (AWS) el 30/11/2026: ver [S3 en AWS](#s3-en-aws-linux-2-000-usuarios-concurrentes).
- **Las 4 instancias rinden menos que los 4 workers en la misma máquina.** Cada instancia usa el *event loop*
  Proactor de Windows, más lento que el de los workers, y k6 compite por la misma CPU. Aun así, a 2 000 usuarios
  los errores bajan de 10,3 % a 2,8 %.
- **`GET /portal` sigue siendo el endpoint más pesado:** devuelve unos 98 KB por llamada, con todo el catálogo.
- **Las estadísticas CRED (`/his/stats`) se comportan como el resto** aunque abarcan toda la población de HIS:
  leen la tabla precalculada `his_coverage_children` (caché persistente) y no consultan SQL Server.

**Pendiente** (cambia el contrato entre front y back, o requiere otro entorno):

1. Separar el catálogo (paquetes, prestaciones, establecimientos) de `GET /portal` y cachearlo.
2. Paginar `GET /children` y `GET /child-controls`. Sin filtro, `/child-controls` pesa 490 KB.
3. ~~Repetir la prueba en Linux/Docker, con k6 en otra máquina.~~ Hecho en AWS (sección siguiente).

## S3 en AWS (Linux): 2 000 usuarios concurrentes

**Fecha:** 30/11/2026 · **Región:** us-east-2. CloudFront (HTTPS) → ALB (*round robin*) → réplicas del backend
(Docker, 1 proceso cada una, en una sola EC2) → RDS PostgreSQL (db.t4g.micro) + RDS SQL Server (HIS, BDHIS_PRUEBA).
k6 v2.4.0 corre en **otra** EC2 (m7i-flex.large) de la misma región. Modo directo: 0 → 2 000 usuarios en 60 s,
300 s sostenidos y 30 s de bajada. **Objetivo:** p95 < 2 s y errores < 1 %.

| | Prueba 1 | Prueba 2 | Prueba 3 (mezcla real) |
|---|---|---|---|
| Carpeta | `resultados/aws-2000/20261130-092518/` | `resultados/aws-2000/20261130-101953/` | `resultados/aws-2000/20261130-120154/` |
| EC2 de la aplicación | t3.micro (1 GB) | m7i-flex.large (8 GB) | m7i-flex.large (8 GB) |
| Réplicas del backend | 2 | 4 | 4 |
| Mezcla de usuarios | 70 % coordinador · 30 % padre | 70 % coordinador · 30 % padre | 20 coordinadores · 1 980 padres |
| Peticiones (req/s) | 96 704 (240 req/s) | 72 895 (182 req/s) | 42 392 (106 req/s) |
| Errores | 24,26 % (≈ 9,8 % sin los 403 de `/portal`) | 21,36 % (≈ 6,7 % sin los 403 de `/portal`) | 12,29 % |
| p95 | 21 852 ms | 29 242 ms | 38 427 ms |
| Reparto por réplica (`X-Instance`) | 49,2 % / 50,0 % · otros 0,8 % | 24,9 / 24,8 / 24,9 / 24,8 % · otros 0,6 % | 24,6 / 24,7 / 24,4 / 24,7 % · otros 1,5 % |
| Cuello de botella | La EC2 de la aplicación (1 GB) | RDS PostgreSQL (db.t4g.micro) | RDS SQL Server (HIS) |
| Resultado | ❌ No cumple | ❌ No cumple | ❌ No cumple |

`otros` son respuestas sin `X-Instance` (502/504 del ALB o CloudFront y *timeouts*). Cada carpeta tiene el informe
(`informe.md`), los gráficos de reparto (`reparto.png`, `reparto-tiempo.png`), el panel de k6 (`reporte-k6.html`)
y el resumen completo (`resumen.json`).

**Advertencia sobre las pruebas 1 y 2.** Todos los `GET /portal` respondieron **403** (13 986 en la prueba 1 y
10 732 en la prueba 2): la cuenta de padre `usuario` que crea `seed --no-demo` no tiene registro de apoderado.
Eso suma unos 15 puntos a su tasa de errores. Los errores reales por carga (500, 502 y *timeouts*) son ≈ 9,8 % en
la prueba 1 y ≈ 6,7 % en la prueba 2.

**Por qué la prueba 3 usa la mezcla real.** En el uso previsto hay pocos coordinadores (≈ 1 %) y muchos padres
(≈ 99 %), no 70/30. La prueba 3 usa 20 coordinadores y 1 980 padres (variable `COORDINADORES` de k6, parámetro
`-Coordinadores` del script). El padre es una cuenta registrada por `/auth/register` con un niño de BDHIS_PRUEBA
verificado por HIS; sus credenciales están en SSM (`/sicna/usuarios/padre-carga` y el usuario en
`/sicna/config/padre-carga-usuario`), así que ya no hay 403.

**Análisis**

- **El balanceo funciona:** en las tres pruebas el ALB reparte casi exacto entre réplicas (desvío ≤ 0,4 puntos sobre las respuestas con `X-Instance`).
- **Prueba 1:** la t3.micro (1 GB) se satura: es el cuello de botella.
- **Prueba 2:** con 8 GB y 4 réplicas, la CPU de la aplicación queda en 65–72 % (CloudWatch). El límite pasa a
  RDS PostgreSQL: CPU 87–94 % y 61–64 conexiones (pool lleno). SQL Server queda en 36–43 %.
- **Prueba 3:** RDS SQL Server (HIS) se mantiene en 94–95 % de CPU, la EC2 de la aplicación llega al 100 % y
  PostgreSQL queda en 35–71 %. Casi todos los errores son de `/portal`: de 20 731 peticiones, 3 332 respondieron
  500, 155 respondieron 502 y 189 fueron *timeouts*. La causa: **el portal del padre consulta HIS en vivo en cada
  visita** (hallazgo CN1 de `specs/ANALISIS-CONSISTENCIA.md`), así que con 99 % de padres la carga cae sobre SQL Server.
- **Ninguna prueba cumple el objetivo con 2 000 usuarios en los recursos del plan gratuito.** El resultado local
  sigue en pie: con 4 workers en Windows cumple hasta 1 000 usuarios.

**Mejoras propuestas** (no implementadas; los recursos del plan gratuito no alcanzan para validarlas):

1. Cachear los datos de HIS por padre (o en Redis) para que `/portal` no consulte SQL Server en cada visita.
2. Una RDS más grande o una réplica de lectura.
3. Limitar las consultas a HIS desde el portal (*rate limit* por padre, CN1).

**Cómo repetirla** (desde `srs-back/`, con el despliegue de AWS creado y, una vez, `tests/quality/aws/activar-mfa-coordinador.ps1`;
`-SoloPlan` muestra lo que se crearía y el costo sin crear nada):

```powershell
tests/quality/aws/prueba-carga.ps1 -Confirmado -Modo directo -Usuarios 2000 -Coordinadores 20 -TipoInstancia m7i-flex.large
```

Cada corrida cuesta ~US$1 (generador, CloudFront y ALB). El despliegue con la EC2 de 8 GB cuesta ~US$4,5 por día.

## S4 · Disponibilidad: HIS-MINSA no responde

Se levantó un segundo backend con `MSSQL_HOST=10.255.255.1`, una IP sin servidor.

| Comprobación | Antes | Después de las mejoras |
|---|---|---|
| Primera consulta, que descubre que HIS no responde | 5 s | 5 s (`login_timeout=5`) |
| Consulta directa a HIS (`/his/children/{dni}`) | 503 en ~5 s | 503 en **12 ms** (*circuit breaker*) |
| Resumen CRED (`/his/summary`) | 200 + aviso `his_error` en ~5 s | 200 + aviso en **13 ms** |
| Portal del padre (cargas siguientes) | 200 en 5 s, cada vez | 200 en **~15 ms** |
| Estadísticas CRED (`/his/stats`) | 200 en 26 ms (salen de PostgreSQL) | igual |
| Padrón SICNA (`/children`) y catálogo | 200 en 13 ms | igual |
| Medida (≤ 6 s y el resto operativo) | Cumple | Cumple |

Antes, el portal esperaba el tiempo límite de HIS en **cada** carga, aunque el padre no tuviera hijos de HIS,
porque buscaba hijos nuevos en SQL Server cada vez. Ahora lo hace como máximo cada 10 minutos por padre, y el
*circuit breaker* evita esperar de nuevo mientras HIS siga caído.

## S5 · Integridad: controles CRED válidos y sin duplicados

| Intento (sobre un niño de prueba `QA-…`) | Respuesta |
|---|---|
| Control con fecha anterior al nacimiento | 400 *"…entre la fecha de nacimiento y hoy"* ✅ |
| Control con fecha futura | 400 ✅ |
| Control `completed` sin fecha | 400 ✅ |
| Control válido | 201 ✅ |
| El mismo control otra vez | 409 *"El niño ya tiene un control para esa prestación"*: restricción `UNIQUE (child_id, service_id)` ✅ |
| Controles guardados para esa prestación | **1** (0 inválidos, 0 duplicados) ✅ |

## S6 · Trazabilidad: todo cambio queda auditado

| Comprobación | Resultado |
|---|---|
| El administrador modifica la dirección del niño de prueba | Registro `UPDATE` con `user_id` del administrador y el valor nuevo ✅ |
| Alta del niño | Registro `INSERT` ✅ |
| Alta del control por el coordinador | Registro `INSERT` con `user_id` del coordinador ✅ |
| `GET /audit-logs/verify` | `ok = true`: la cadena HMAC de auditoría está íntegra ✅ |

Al final, la prueba borra el control y desactiva el niño de prueba.

## S7 · Mantenibilidad: dependencias entre capas

`tests/quality/test_s7_mantenibilidad_arquitectura.py` analiza el código (AST) de los 22 módulos:

- `domain/`: 0 imports de FastAPI, Pydantic, asyncpg, pymssql, repositorios o handlers ✅
- `services/`: 0 imports de framework o drivers y 0 de handlers ✅
- `services/` solo accede a datos por repositorios ✅. La única excepción que había,
  `his/services/his_territory_service.py`, se corrigió: su SQL está ahora en `repositories/his_territory_repository.py`.

Corre en GitHub Actions con el resto de pytest, así que una nueva violación hace fallar el CI.

## Archivos

| Archivo | Contenido |
|---|---|
| `resultados/antes-1-proceso/` | k6 antes de las mejoras: resumen, tabla por escalón y salida |
| `resultados/despues-4-workers/` | k6 con 4 workers, incluido el error de `select()` de Windows |
| `resultados/despues-4-instancias/` | k6 con 4 instancias y reparto de carga |
| `resultados/aws-2000/` | k6 con 2 000 usuarios en AWS: pruebas `20261130-092518`, `20261130-101953` y `20261130-120154` |
| `resultados/newman-s1-s2-s5-s6.txt` | Newman después de las mejoras, con 4 workers (seguridad, integridad, trazabilidad) |
| `resultados/newman-s4-his-caido.txt` | Newman después de las mejoras (disponibilidad) |

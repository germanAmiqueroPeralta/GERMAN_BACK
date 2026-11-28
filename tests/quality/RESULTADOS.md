# Resultados de las pruebas de escenarios de calidad

**Fecha:** 28/11/2026 · **Entorno:** laptop Intel Core Ultra 5 225U (14 hilos), 23 GB RAM, Windows 11.
Backend FastAPI con **un solo proceso** de uvicorn (igual que el `Dockerfile`), PostgreSQL 18 y SQL Server
(BDHIS_PRUEBA) en la misma máquina. k6 también corre en la misma máquina, así que compite por la CPU.

## Resumen

| Escenario | Atributo | Herramienta | Resultado |
|---|---|---|---|
| S1 · El padre solo accede a sus hijos | Seguridad | Postman/Newman | ✅ Cumple (100 % de intentos rechazados) |
| S2 · El coordinador no administra la plataforma | Seguridad | Postman/Newman | ✅ Cumple (100 % rechazados con el permiso indicado) |
| S3 · Hasta 2 000 usuarios concurrentes | Rendimiento y escalabilidad | k6 | ❌ No cumple: el objetivo se alcanza solo hasta ~100 usuarios |
| S4 · HIS-MINSA no responde | Disponibilidad | Postman/Newman | ✅ Cumple (HIS responde 503 en ~5 s; el resto sigue funcionando) |
| S5 · Controles CRED válidos y sin duplicados | Integridad | Postman/Newman | ✅ Cumple (0 inválidos, 0 duplicados) |
| S6 · Todo cambio queda auditado | Trazabilidad | Postman/Newman | ✅ Cumple (autor, acción y valores; cadena íntegra) |
| S7 · Capas sin dependencias de framework ni BD | Mantenibilidad | pytest (CI) | ✅ Cumple (303 comprobaciones), con 1 deuda técnica registrada |

Newman: **84 comprobaciones, 0 fallidas** (68 en S1/S2/S5/S6 y 16 en S4).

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
y 30 % como padre (portal familiar y reclamos), con 1 a 3 s de pausa entre acciones.
**Objetivo:** p95 < 2 s y errores < 1 %.

| Usuarios concurrentes | Peticiones | req/s | Mediana | p95 | p99 | Errores | Cumple |
|---:|---:|---:|---:|---:|---:|---:|:---:|
| 100 | 2 285 | 76 | 285 ms | 785 ms | 1 152 ms | 0,0 % | ✅ |
| 250 | 2 211 | 74 | 1 903 ms | 6 854 ms | 10 634 ms | 0,0 % | ❌ |
| 500 | 10 707 | 178 | 1 250 ms | 6 216 ms | 14 562 ms | 0,1 % | ❌ |
| 1 000 | 12 172 | 203 | 3 020 ms | 11 157 ms | 16 530 ms | 0,0 % | ❌ |
| 1 500 | 10 418 | 174 | 6 011 ms | 20 080 ms | 30 296 ms | 3,1 % | ❌ |
| 2 000 | 21 284 | 177 | 8 540 ms | 26 082 ms | 38 837 ms | 10,3 % | ❌ |

Total: 88 544 peticiones en 9,7 min · 3,79 % de errores · p95 global 19,5 s.
El desglose por endpoint está en [`resultados/k6-por-escalon.md`](resultados/k6-por-escalon.md).

**Análisis**

- **Techo de throughput: ~175–200 req/s.** Desde 500 usuarios el número de peticiones por segundo deja de crecer;
  los usuarios extra solo hacen cola y el tiempo de respuesta sube.
- **Los errores aparecen desde ~1 500 usuarios:** 3 343 respuestas 500 *"Error al validar la sesión"* y 9 timeouts de 60 s.
  Cada petición valida la sesión y los permisos en PostgreSQL. El pool tiene como máximo **20 conexiones**
  y espera 15 s para obtener una (`POOL_MAX_SIZE` y `POOL_ACQUIRE_TIMEOUT` en `src/core/db/connection.py`).
  Al agotarse, la petición falla.
- **`GET /portal` es el endpoint más pesado:** 1,25 s de p95 ya con 100 usuarios, y 45 s con 2 000.
  Devuelve unos 98 KB por llamada: hijos, controles, todo el catálogo y los establecimientos.
- **Las estadísticas CRED (`/his/stats`) se comportan como el resto** aunque abarcan toda la población de HIS:
  leen la tabla precalculada `his_coverage_children` (caché persistente) y no consultan SQL Server.
- **Sin paginación:** `GET /children` y `GET /child-controls` (sin filtro) devuelven todos los registros.
  Sin filtro, `/child-controls` pesa 490 KB.

**Mejoras recomendadas** (en orden de impacto):

1. Ejecutar varios procesos: `uvicorn --workers N` o `gunicorn -k uvicorn.workers.UvicornWorker`, y escalar
   horizontalmente detrás de un balanceador. Para eso, el rate limit en memoria tendría que pasar a Redis.
2. Cachear en memoria, con un TTL corto, la validación de sesión y los permisos por usuario. Hoy son 2 consultas por petición.
3. Ajustar el tamaño del pool de PostgreSQL al número de procesos, sin pasar de `max_connections`.
4. Dividir `GET /portal` y cachear el catálogo (paquetes, prestaciones, establecimientos), que casi no cambia.
5. Paginar `GET /children` y `GET /child-controls`.

## S4 · Disponibilidad: HIS-MINSA no responde

Se levantó un segundo backend con `MSSQL_HOST=10.255.255.1`, una IP sin servidor.

| Comprobación | Resultado |
|---|---|
| Consulta directa a HIS (`/his/children/{dni}`) | 503 *"No se pudo conectar con HIS-MINSA"* en ~5 s (`login_timeout=5`) ✅ |
| Resumen CRED (`/his/summary`) | 200 con aviso `his_error` y la cobertura precalculada en ~5 s ✅ |
| Estadísticas CRED (`/his/stats`) | 200 en 26 ms, porque salen de PostgreSQL ✅ |
| Padrón SICNA (`/children`) y catálogo | 200 en 13 ms ✅ |
| Portal del padre | 200 en 5 s ✅, pero ver la observación |
| Medida (≤ 6 s y el resto operativo) | Cumple |

**Observación:** el portal del padre de prueba tardó 5 s aunque sus 3 hijos están registrados en SICNA y no en HIS.
El portal espera el tiempo límite de HIS en cada carga. Conviene no consultar HIS cuando el padre no tiene
hijos vinculados de HIS, o recordar unos segundos que HIS está caído (patrón *circuit breaker*).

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
- `services/` solo accede a datos por repositorios ✅. Excepción registrada como deuda técnica:
  `his/services/his_territory_service.py` usa `get_connection` y `sqlserver_fetch` directamente.

Corre en GitHub Actions con el resto de pytest, así que una nueva violación hace fallar el CI.

## Archivos

| Archivo | Contenido |
|---|---|
| `resultados/k6-resumen.txt` / `.json` | Resumen y métricas completas de k6 |
| `resultados/k6-por-escalon.md` | Tabla por escalón y por endpoint |
| `resultados/k6-salida.txt` | Salida de consola de k6 |
| `resultados/newman-s1-s2-s5-s6.txt` | Salida de Newman (seguridad, integridad, trazabilidad) |
| `resultados/newman-s4-his-caido.txt` | Salida de Newman (disponibilidad) |

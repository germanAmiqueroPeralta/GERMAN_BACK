# Pruebas de escenarios de atributos de calidad

| Escenario | Atributo | Herramienta | Archivo |
|---|---|---|---|
| S1 | Seguridad: el padre solo accede a sus hijos | Postman + Newman | `postman/SICNA-escenarios-calidad.postman_collection.json` |
| S2 | Seguridad: el coordinador no administra la plataforma | Postman + Newman | idem |
| S3 | Rendimiento y escalabilidad: hasta 2 000 usuarios concurrentes | k6 | `k6/carga-2000-usuarios.js` |
| S4 | Disponibilidad: HIS-MINSA no responde | Postman + Newman | idem (carpeta S4) |
| S5 | Integridad: controles CRED válidos y sin duplicados | Postman + Newman | idem |
| S6 | Trazabilidad: todo cambio queda auditado | Postman + Newman | idem |
| S7 | Mantenibilidad: capas sin dependencias de framework ni BD | pytest (corre en CI) | `test_s7_mantenibilidad_arquitectura.py` |

Los resultados de la última ejecución están en `resultados/`.

## Requisitos

- Backend corriendo (`uvicorn main:app --port 8000`) con la BD sembrada (`python -m scripts.seed`):
  usuarios `admin`, `coordinador` y `usuario`.
- [k6](https://grafana.com/docs/k6/latest/set-up/install-k6/) (`winget install GrafanaLabs.k6`).
- Node.js para Newman (`npx newman`). La colección también se puede importar en Postman.

## S1, S2, S5, S6 · Postman / Newman

```bash
npx newman run tests/quality/postman/SICNA-escenarios-calidad.postman_collection.json \
  -e tests/quality/postman/SICNA-local.postman_environment.json \
  --folder "00 Preparacion (datos de referencia)" \
  --folder "S1 Seguridad - el padre solo accede a sus hijos" \
  --folder "S2 Seguridad - el coordinador no administra la plataforma" \
  --folder "S5 Integridad - controles CRED validos y sin duplicados" \
  --folder "S6 Trazabilidad - todo cambio queda auditado"
```

S5 crea un niño de prueba (`QA-…`) y un control; S6 los audita y al final borra el control y desactiva el niño.
El login permite 10 intentos por minuto por IP: no ejecutar la colección más de una vez por minuto.

## S4 · HIS-MINSA no responde

Se levanta un **segundo** backend que apunta a un SQL Server que no contesta (IP sin servidor),
y se ejecuta solo la carpeta S4 contra él:

```bash
MSSQL_HOST=10.255.255.1 uvicorn main:app --port 8011
npx newman run tests/quality/postman/SICNA-escenarios-calidad.postman_collection.json \
  -e tests/quality/postman/SICNA-local.postman_environment.json \
  --env-var base_url=http://127.0.0.1:8011 \
  --folder "S4 Disponibilidad - HIS-MINSA no responde"
```

## S3 · Carga con k6

```bash
k6 run tests/quality/k6/carga-2000-usuarios.js                 # hasta 2 000 VU (~10 min)
k6 run -e MAX_VUS=200 tests/quality/k6/carga-2000-usuarios.js  # prueba corta
# Varias instancias del backend (k6 reparte los usuarios entre ellas, como un balanceador):
k6 run -e BASE_URLS=http://127.0.0.1:8005,http://127.0.0.1:8006 tests/quality/k6/carga-2000-usuarios.js

# Tabla por escalon a partir de la salida CSV:
k6 run --out csv=metricas.csv tests/quality/k6/carga-2000-usuarios.js
python tests/quality/k6/analizar_escalones.py metricas.csv
```

En Windows, `uvicorn --workers N` no admite mas de ~512 conexiones por proceso (usa `select()`): para medir
2 000 usuarios usar Linux/Docker, o varias instancias de un proceso en puertos distintos.

Etapas (escalones que se mantienen): 100, 250, 500, 1 000, 1 500 y 2 000 VU; 2 min sostenidos en 2 000 y bajada.
70 % de los VU actúan como coordinador y 30 % como padre. Umbrales: errores < 1 % y p95 < 2 s.

Otras variables: `MODO=directo` (0 → `MAX_VUS` en `RAMPA_SEG`=60 s, `DURACION_SEG`=300 s sostenidos, `BAJADA_SEG`=30 s),
`STAFF_TOTP_SECRET` (clave TOTP base32 del coordinador si tiene MFA; pasarla por el entorno, no con `-e`) e `INSTANCIAS`
(réplicas a desglosar, por defecto `backend-1,backend-2`). Cada respuesta se cuenta según su cabecera `X-Instance`
(métrica `peticiones_por_instancia`). Al terminar se escriben `resumen.json`, `resumen.txt` y `reparto.json` en `RESULTS_DIR`.

```bash
k6 run -e MODO=directo -e MAX_VUS=20 -e DURACION_SEG=30 --out csv=metricas.csv.gz tests/quality/k6/carga-2000-usuarios.js
python tests/quality/aws/informe_carga.py <carpeta>   # reparto.png, reparto-tiempo.png e informe.md (PNG con matplotlib)
```

## S3 en AWS · 2 000 usuarios contra CloudFront (`aws/`)

1. Una sola vez: `aws\activar-mfa-coordinador.ps1` activa el MFA del coordinador por la API pública y guarda la clave
   TOTP y los códigos de respaldo en SSM (`/sicna/usuarios/coordinador-totp`, `/sicna/usuarios/coordinador-recuperacion`).
2. `aws\prueba-carga.ps1 -SoloPlan` muestra qué se crearía y el costo estimado (no crea nada).
3. `aws\prueba-carga.ps1 -Confirmado` crea un generador EC2 temporal (c7i.xlarge) en us-east-2, ejecuta k6 en modo
   `directo` contra la URL de CloudFront, cuenta las peticiones de backend-1 y backend-2 (k6 + `docker logs`), descarga
   los resultados a `resultados/aws-2000/<marca>/` y **siempre** borra el generador, su rol y su grupo de seguridad.

## S7 · Arquitectura

```bash
python -m pytest tests/quality
```

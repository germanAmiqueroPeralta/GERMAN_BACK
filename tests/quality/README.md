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

## S7 · Arquitectura

```bash
python -m pytest tests/quality
```

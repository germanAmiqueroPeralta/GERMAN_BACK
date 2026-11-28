# Reporte de cobertura de pruebas

**Fecha:** 28/11/2026 · Se genera automáticamente en cada ejecución de GitHub Actions (workflow **Pruebas**).

## Resumen

| Parte | Herramienta | Pruebas | Cobertura |
|---|---|---:|---:|
| Backend (`GERMAN_BACK`) | pytest + pytest-cov | 422 | **48,0 %** de líneas y ramas de `src/` |
| Frontend (`GERMAN_FRONT`) | `bun test --coverage` (API compatible con Jest) | 44 | **92,9 %** de líneas y **93,8 %** de funciones de la lógica de negocio que cargan las pruebas (`lib/`) |

## Backend por capa

| Capa | Líneas cubiertas | Cobertura | Qué la cubre |
|---|---:|---:|---|
| `core/routes` (registro de rutas) | 46 / 46 | 100,0 % | Pruebas de API (`tests/api`) |
| `domain/` (entidades y reglas puras) | 532 / 612 | **86,9 %** | Pruebas unitarias |
| Rutas (`*_route.py`) | 396 / 519 | 76,3 % | Pruebas de API |
| `core/security` (JWT, TOTP, contraseñas, cifrado) | 219 / 293 | 74,7 % | Pruebas unitarias de seguridad |
| `core/config` | 79 / 110 | 71,8 % | Pruebas de API |
| `services/` (casos de uso y validaciones) | 1 037 / 1 973 | 52,6 % | Pruebas unitarias con dobles de prueba |
| `handlers/` (presentación) | 1 295 / 2 877 | 45,0 % | Pruebas de API (rutas protegidas) |
| `repositories/` (SQL) | 766 / 1 809 | 42,3 % | Sin pruebas unitarias: necesitan PostgreSQL |
| `core/db` (pools, SQL Server, líder) | 93 / 236 | 39,4 % | Circuit breaker y caché probados; conexiones reales no |
| **Total** | **4 541 / 8 608** | **48,0 %** | |

Los `seeders/` y los `__init__.py` no cuentan (`.coveragerc`).

**Lectura del resultado**

- **Las reglas de negocio están bien cubiertas:** el dominio tiene 86,9 % y las validaciones de niños, paquetes,
  prestaciones, controles CRED y reclamos tienen pruebas de cada regla, incluidas las de la cobertura CRED de HIS.
- **La cobertura baja en las capas que hablan con la base de datos** (repositorios, handlers, `core/db`). En CI no
  hay PostgreSQL ni SQL Server, así que esas capas se prueban de otra forma: con la colección de Postman contra el
  sistema real (84 comprobaciones) y con la prueba de carga de k6. Ver `tests/quality/RESULTADOS.md`.
- **Siguiente paso para subirla:** pruebas de integración con un PostgreSQL de prueba en CI (servicio `postgres`
  en GitHub Actions) para cubrir los repositorios.

## Frontend

| Archivo | Funciones | Líneas |
|---|---:|---:|
| `lib/csp.ts` (política de seguridad) | 100 % | 100 % |
| `lib/dashboard/coverage.ts` (porcentaje de cobertura) | 100 % | 100 % |
| `lib/sisnat/catalog.ts` (catálogo CRED) | 100 % | 100 % |
| `lib/sisnat/dates.ts` (fechas y edad) | 87,5 % | 96,3 % |
| `lib/sisnat/logic.ts` (reglas CRED, CSV seguro) | 81,4 % | 68,1 % |
| **Total** | **93,8 %** | **92,9 %** |

Bun mide **solo los archivos que importan las pruebas**: la lógica de negocio del front. Los componentes de React
(pantallas) no tienen pruebas unitarias, así que no entran en ese porcentaje.

## Cómo generarlo

```bash
# Backend (srs-back): reporte en consola, HTML en coverage/html/index.html y XML en coverage/coverage.xml
python -m pytest --cov --cov-report=term --cov-report=html --cov-report=xml

# Frontend (srs-front): reporte en consola y lcov en coverage/lcov.info
bun test --coverage
```

En GitHub: pestaña **Actions → Pruebas → la última ejecución**. El porcentaje aparece en el resumen de la
ejecución y los reportes completos se descargan desde **Artifacts** (`cobertura-backend` con el HTML navegable;
`reporte-pruebas-frontend` con `lcov.info`).

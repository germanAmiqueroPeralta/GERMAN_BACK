# Prueba de carga de SICNA — resultados de k6

Generado: 2026-11-30 08:43 UTC

## Configuración

| Parámetro | Valor |
|---|---|
| Modo | directo |
| Usuarios virtuales máximos | 5 |
| Duración medida por k6 | 47 s |
| Mezcla de usuarios | 70 % coordinador (padrón, catálogo, estadísticas HIS) · 30 % padre (portal y reclamos) |

## Resultados globales

| Métrica | Valor |
|---|---|
| Peticiones HTTP | 164 (3.5 req/s) |
| Tasa de error HTTP | 0.00 % |
| Errores funcionales (no 200 o sin JSON) | 0.00 % |
| Tiempo de respuesta promedio / mediana | 199 ms / 184 ms |
| p90 / p95 / p99 | 277 ms / 306 ms / 359 ms |
| Máximo | 512 ms |

**Umbrales (p95 < 2 000 ms y errores < 1 %): CUMPLE**

| Métrica | Umbral | Resultado |
|---|---|:---:|
| `errores_funcionales` | `rate<0.01` | OK |
| `http_req_duration` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /care-packages}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /care-services}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /child-controls?child_id}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /children}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /health-facilities}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /his/stats}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /portal/claims}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /portal}` | `p(95)<2000` | OK |
| `http_req_duration{rol:coordinador}` | `p(95)<2000` | OK |
| `http_req_duration{rol:padre}` | `p(95)<2000` | OK |
| `http_req_failed` | `rate<0.01` | OK |

## Reparto entre réplicas del backend

Cada respuesta se cuenta según su cabecera `X-Instance` (métrica `peticiones_por_instancia` de k6). `otros` = respuestas sin cabecera (errores 502/504 de CloudFront/ALB o timeouts).

| Réplica | Peticiones | % | p95 |
|---|---:|---:|---:|
| backend-1 | 82 | 50.00 % | 314 ms |
| backend-2 | 82 | 50.00 % | 296 ms |
| **Total** | **164** | 100 % | |

![Reparto entre réplicas](reparto.png)

![Peticiones por réplica cada 10 s](reparto-tiempo.png)

Serie en tabla: `reparto-tiempo.csv` (peticiones por réplica cada 10 s y usuarios virtuales).

## Conteo en los contenedores (evidencia del lado del servidor)

Líneas de acceso `GET/POST /api…` en `docker logs` de cada contenedor durante la prueba, sumando muestras periódicas (incluye los health checks del ALB y de api-lb, unas pocas por minuto).

| Contenedor | Líneas de acceso |
|---|---:|
| backend-1 | 101 |
| backend-2 | 101 |

Validación: una sola ventana (inicio-fin de la mini prueba); incluye health checks del ALB y de api-lb.

Detalle de las muestras y `docker stats`: `contenedores.txt`.

## Archivos

- `resumen.txt`: resumen de k6 en texto
- `resumen.json`: resumen completo de k6 (todas las métricas)
- `reparto.json`: reparto por réplica calculado por k6
- `metricas.csv.gz`: todas las muestras de k6 (CSV comprimido)
- `reporte-k6.html`: panel web de k6 exportado (abrir en el navegador)
- `k6-salida.txt`: salida de consola de k6
- `contenedores.txt`: muestras de logs y docker stats de la EC2 de la aplicación

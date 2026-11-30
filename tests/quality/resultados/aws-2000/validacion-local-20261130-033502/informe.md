# Prueba de carga de SICNA — resultados de k6

Generado: 2026-11-30 08:35 UTC

## Configuración

| Parámetro | Valor |
|---|---|
| Modo | directo |
| Usuarios virtuales máximos | 20 |
| Duración medida por k6 | 51 s |
| Mezcla de usuarios | 70 % coordinador (padrón, catálogo, estadísticas HIS) · 30 % padre (portal y reclamos) |

## Resultados globales

| Métrica | Valor |
|---|---|
| Peticiones HTTP | 781 (15.3 req/s) |
| Tasa de error HTTP | 0.00 % |
| Errores funcionales (no 200 o sin JSON) | 0.00 % |
| Tiempo de respuesta promedio / mediana | 11 ms / 6 ms |
| p90 / p95 / p99 | 12 ms / 15 ms / 28 ms |
| Máximo | 2 085 ms |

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
| LAPTOP-09OR00IT | 781 | 100.00 % | 15 ms |
| **Total** | **781** | 100 % | |

![Reparto entre réplicas](reparto.png)

![Peticiones por réplica cada 10 s](reparto-tiempo.png)

Serie en tabla: `reparto-tiempo.csv` (peticiones por réplica cada 10 s y usuarios virtuales).

## Archivos

- `resumen.txt`: resumen de k6 en texto
- `resumen.json`: resumen completo de k6 (todas las métricas)
- `reparto.json`: reparto por réplica calculado por k6
- `metricas.csv.gz`: todas las muestras de k6 (CSV comprimido)
- `reporte-k6.html`: panel web de k6 exportado (abrir en el navegador)

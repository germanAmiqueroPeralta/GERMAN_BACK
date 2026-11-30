# Prueba de carga de SICNA — 2000 usuarios (directo) - 20261130-101953

Generado: 2026-11-30 10:28 UTC

## Configuración

| Parámetro | Valor |
|---|---|
| Destino | https://d17ss5esi1cvf7.cloudfront.net |
| Arquitectura | CloudFront (HTTPS) -> ALB (round robin) -> backend-1 .. backend-4 (4 réplicas de 1 proceso, Docker, 1 EC2 m7i-flex.large) -> RDS PostgreSQL + RDS SQL Server (HIS) |
| EC2 de la aplicación | m7i-flex.large |
| Réplicas del backend | 4 (backend-1, backend-2, backend-3, backend-4) |
| Modo | directo |
| Usuarios virtuales máximos | 2000 |
| Etapas | 0 -> 2000 VU en 60 s, 300 s sostenidos, bajada 30 s |
| Generador de carga | EC2 m7i-flex.large (Amazon Linux 2023, ami-07c7e8b60dec8165c) en us-east-2, k6 v2.4.0 |
| Región | us-east-2 |
| Inicio (UTC) | 2026-11-30 10:19:53 |
| Duración medida por k6 | 399 s |
| Mezcla de usuarios | 70 % coordinador (padrón, catálogo, estadísticas HIS) · 30 % padre (portal y reclamos) |

## Resultados globales

| Métrica | Valor |
|---|---|
| Peticiones HTTP | 72 895 (182.5 req/s) |
| Tasa de error HTTP | 21.36 % |
| Errores funcionales (no 200 o sin JSON) | 21.37 % |
| Tiempo de respuesta promedio / mediana | 8 529 ms / 4 781 ms |
| p90 / p95 / p99 | 22 894 ms / 29 242 ms / 45 124 ms |
| Máximo | 60 011 ms |

**Umbrales (p95 < 2 000 ms y errores < 1 %): NO CUMPLE**

| Métrica | Umbral | Resultado |
|---|---|:---:|
| `errores_funcionales` | `rate<0.01` | FALLA |
| `http_req_duration` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /care-packages}` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /care-services}` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /child-controls?child_id}` | `p(95)<2000` | OK |
| `http_req_duration{name:GET /children}` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /health-facilities}` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /his/stats}` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /portal/claims}` | `p(95)<2000` | FALLA |
| `http_req_duration{name:GET /portal}` | `p(95)<2000` | FALLA |
| `http_req_duration{rol:coordinador}` | `p(95)<2000` | FALLA |
| `http_req_duration{rol:padre}` | `p(95)<2000` | FALLA |
| `http_req_failed` | `rate<0.01` | FALLA |

## Reparto entre réplicas del backend

Cada respuesta se cuenta según su cabecera `X-Instance` (métrica `peticiones_por_instancia` de k6). `otros` = respuestas sin cabecera (errores 502/504 de CloudFront/ALB o timeouts).

| Réplica | Peticiones | % | p95 |
|---|---:|---:|---:|
| backend-1 | 18 178 | 24.94 % | 26 454 ms |
| backend-2 | 18 077 | 24.80 % | 39 148 ms |
| backend-3 | 18 129 | 24.87 % | 22 998 ms |
| backend-4 | 18 110 | 24.84 % | 20 870 ms |
| otros | 401 | 0.55 % | - |
| **Total** | **72 895** | 100 % | |

Reparto ideal con 4 réplicas: 25.0 % cada una (sobre las respuestas con `X-Instance`). Mayor desvío: 0.1 puntos (24.9 %–25.1 %).

![Reparto entre réplicas](reparto.png)

![Peticiones por réplica cada 10 s](reparto-tiempo.png)

Serie en tabla: `reparto-tiempo.csv` (peticiones por réplica cada 10 s y usuarios virtuales).

## Conteo en los contenedores (evidencia del lado del servidor)

Líneas de acceso `GET/POST /api…` en `docker logs` de cada contenedor durante la prueba, sumando muestras periódicas (incluye los health checks del ALB y de api-lb, unas pocas por minuto).

| Contenedor | Líneas de acceso | Respuestas 5xx |
|---|---:|---:|
| backend-1 | 18 180 | 801 |
| backend-2 | 18 203 | 2 433 |
| backend-3 | 18 259 | 642 |
| backend-4 | 18 240 | 565 |

Muestras: 8 (0 fallidas; una muestra fallida no pierde datos, la siguiente ventana la cubre). 5xx registrados: backend-1=801, backend-2=2433, backend-3=642, backend-4=565.

Detalle de las muestras y `docker stats`: `contenedores.txt`.

## Costo estimado de la prueba

| Concepto | USD |
|---|---:|
| EC2 m7i-flex.large (~18 min on-demand) | 0.06 |
| EBS gp3 16 GB + IPv4 pública del generador | 0.00 |
| CloudFront: ~621k solicitudes HTTPS (0,01 USD/10k; 0 si hay capa gratuita) | 0.62 |
| CloudFront: ~3.55 GB de salida (0,085 USD/GB; 0 si hay capa gratuita) | 0.30 |
| ALB: LCU extra durante la prueba (aprox.) | 0.02 |
| SSM Run Command, S3 (resultados ~50 MB), IAM | 0.01 |
| **Total aproximado** | **1.02** |

Precios on-demand aproximados de us-east-2; verificar en https://calculator.aws/.

## Archivos

- `resumen.txt`: resumen de k6 en texto
- `resumen.json`: resumen completo de k6 (todas las métricas)
- `reparto.json`: reparto por réplica calculado por k6
- `metricas.csv.gz`: todas las muestras de k6 (CSV comprimido)
- `reporte-k6.html`: panel web de k6 exportado (abrir en el navegador)
- `k6-salida.txt`: salida de consola de k6
- `contenedores.txt`: muestras de logs y docker stats de la EC2 de la aplicación
- `plan.json`: configuración de la corrida

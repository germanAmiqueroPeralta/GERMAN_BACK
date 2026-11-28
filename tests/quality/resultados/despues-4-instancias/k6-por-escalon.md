| Usuarios concurrentes | Peticiones | req/s | Mediana | p95 | p99 | Errores | Cumple (p95 < 2 s y errores < 1 %) |
|---:|---:|---:|---:|---:|---:|---:|:---:|
| 100 | 2 995 | 100 | 18 ms | 64 ms | 133 ms | 0.0 % | Sí |
| 250 | 6 381 | 213 | 129 ms | 559 ms | 1 084 ms | 0.0 % | Sí |
| 500 | 18 272 | 305 | 408 ms | 1 990 ms | 3 804 ms | 0.0 % | Sí |
| 1 000 | 17 790 | 296 | 1 511 ms | 7 112 ms | 11 768 ms | 0.0 % | No |
| 1 500 | 16 002 | 267 | 3 301 ms | 15 008 ms | 24 534 ms | 0.4 % | No |
| 2 000 | 33 390 | 278 | 3 905 ms | 18 961 ms | 32 197 ms | 2.8 % | No |

p95 por endpoint y escalón:

| Endpoint | 100 VU | 250 VU | 500 VU | 1 000 VU | 1 500 VU | 2 000 VU |
|---|---:|---:|---:|---:|---:|---:|
| GET /care-packages | 43 ms | 341 ms | 1 363 ms | 5 007 ms | 9 916 ms | 15 077 ms |
| GET /care-services | 44 ms | 334 ms | 1 293 ms | 4 799 ms | 9 784 ms | 13 973 ms |
| GET /child-controls?child_id | 40 ms | 356 ms | 1 290 ms | 4 789 ms | 9 961 ms | 14 102 ms |
| GET /children | 42 ms | 372 ms | 1 349 ms | 5 097 ms | 10 209 ms | 15 053 ms |
| GET /health-facilities | 48 ms | 349 ms | 1 260 ms | 4 759 ms | 9 668 ms | 14 082 ms |
| GET /his/stats | 72 ms | 552 ms | 1 932 ms | 6 355 ms | 12 411 ms | 17 086 ms |
| GET /portal | 159 ms | 1 316 ms | 4 684 ms | 14 642 ms | 30 324 ms | 39 566 ms |
| GET /portal/claims | 51 ms | 510 ms | 2 006 ms | 7 261 ms | 15 873 ms | 20 244 ms |

| Usuarios concurrentes | Peticiones | req/s | Mediana | p95 | p99 | Errores | Cumple (p95 < 2 s y errores < 1 %) |
|---:|---:|---:|---:|---:|---:|---:|:---:|
| 100 | 2 285 | 76 | 285 ms | 785 ms | 1 152 ms | 0.0 % | Sí |
| 250 | 2 211 | 74 | 1 903 ms | 6 854 ms | 10 634 ms | 0.0 % | No |
| 500 | 10 707 | 178 | 1 250 ms | 6 216 ms | 14 562 ms | 0.1 % | No |
| 1 000 | 12 172 | 203 | 3 020 ms | 11 157 ms | 16 530 ms | 0.0 % | No |
| 1 500 | 10 418 | 174 | 6 011 ms | 20 080 ms | 30 296 ms | 3.1 % | No |
| 2 000 | 21 284 | 177 | 8 540 ms | 26 082 ms | 38 837 ms | 10.3 % | No |

p95 por endpoint y escalón:

| Endpoint | 100 VU | 250 VU | 500 VU | 1 000 VU | 1 500 VU | 2 000 VU |
|---|---:|---:|---:|---:|---:|---:|
| GET /care-packages | 381 ms | 4 524 ms | 4 791 ms | 8 266 ms | 15 822 ms | 19 814 ms |
| GET /care-services | 389 ms | 4 803 ms | 4 700 ms | 7 885 ms | 15 196 ms | 18 825 ms |
| GET /child-controls?child_id | 378 ms | 4 452 ms | 4 385 ms | 7 877 ms | 15 109 ms | 18 830 ms |
| GET /children | 408 ms | 4 943 ms | 4 528 ms | 8 666 ms | 15 126 ms | 19 324 ms |
| GET /health-facilities | 390 ms | 5 109 ms | 4 917 ms | 7 966 ms | 16 163 ms | 19 446 ms |
| GET /his/stats | 525 ms | 5 599 ms | 5 966 ms | 10 260 ms | 18 080 ms | 22 472 ms |
| GET /portal | 1 252 ms | 12 405 ms | 18 102 ms | 19 536 ms | 36 027 ms | 44 877 ms |
| GET /portal/claims | 557 ms | 7 270 ms | 6 818 ms | 11 211 ms | 21 503 ms | 26 929 ms |

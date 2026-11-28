| Usuarios concurrentes | Peticiones | req/s | Mediana | p95 | p99 | Errores | Cumple (p95 < 2 s y errores < 1 %) |
|---:|---:|---:|---:|---:|---:|---:|:---:|
| 100 | 3 053 | 102 | 6 ms | 21 ms | 31 ms | 0.0 % | Sí |
| 250 | 7 546 | 252 | 7 ms | 25 ms | 45 ms | 0.0 % | Sí |
| 500 | 29 686 | 495 | 17 ms | 70 ms | 128 ms | 0.0 % | Sí |
| 1 000 | 38 006 | 633 | 446 ms | 1 793 ms | 2 895 ms | 0.0 % | Sí |
| 1 500 | 36 296 | 605 | 1 105 ms | 4 504 ms | 7 592 ms | 0.0 % | No |
| 2 000 | 175 291 | 1461 | 0 ms | 1 265 ms | 5 097 ms | 100.0 % | No |

p95 por endpoint y escalón:

| Endpoint | 100 VU | 250 VU | 500 VU | 1 000 VU | 1 500 VU | 2 000 VU |
|---|---:|---:|---:|---:|---:|---:|
| GET /care-packages | 10 ms | 11 ms | 48 ms | 1 015 ms | 2 788 ms | 2 820 ms |
| GET /care-services | 11 ms | 13 ms | 47 ms | 1 028 ms | 2 891 ms | 0 ms |
| GET /child-controls?child_id | 10 ms | 13 ms | 46 ms | 1 047 ms | 2 783 ms | 0 ms |
| GET /children | 11 ms | 13 ms | 48 ms | 1 018 ms | 2 657 ms | 2 747 ms |
| GET /health-facilities | 9 ms | 13 ms | 48 ms | 1 036 ms | 2 859 ms | 0 ms |
| GET /his/stats | 24 ms | 27 ms | 80 ms | 1 327 ms | 3 458 ms | 2 781 ms |
| GET /portal | 32 ms | 50 ms | 165 ms | 3 417 ms | 9 311 ms | 2 932 ms |
| GET /portal/claims | 16 ms | 18 ms | 73 ms | 1 610 ms | 4 358 ms | 2 753 ms |

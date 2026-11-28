"""Resume la salida CSV de k6 por escalon de usuarios concurrentes.

    k6 run --out csv=metricas.csv tests/quality/k6/carga-2000-usuarios.js
    python tests/quality/k6/analizar_escalones.py metricas.csv > tests/quality/resultados/k6-por-escalon.md

Solo se cuentan las peticiones hechas mientras la carga se MANTIENE en cada nivel (no durante la subida),
segun las etapas definidas en carga-2000-usuarios.js.
"""

import csv
import sys
from collections import defaultdict

# (VU, inicio_s, fin_s) de cada meseta, segun las etapas del script.
PLATEAUS = [(100, 30, 60), (250, 90, 120), (500, 150, 210), (1000, 240, 300), (1500, 330, 390), (2000, 420, 540)]
P95_LIMIT_MS = 2000
ERROR_LIMIT = 0.01


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    k = (len(values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def main(path: str) -> None:
    durations: dict[int, list[float]] = defaultdict(list)
    failed: dict[int, list[float]] = defaultdict(list)
    by_name: dict[tuple[int, str], list[float]] = defaultdict(list)
    start = None

    with open(path, newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            if row["metric_name"] not in ("http_req_duration", "http_req_failed"):
                continue
            if row["scenario"] != "carga_progresiva":
                continue
            ts = float(row["timestamp"])
            start = ts if start is None else min(start, ts)
            level = None
            for vus, a, b in PLATEAUS:
                if a <= ts - start < b:
                    level = vus
                    break
            if level is None:
                continue
            value = float(row["metric_value"])
            if row["metric_name"] == "http_req_duration":
                durations[level].append(value)
                by_name[(level, row["name"])].append(value)
            else:
                failed[level].append(value)

    print("| Usuarios concurrentes | Peticiones | req/s | Mediana | p95 | p99 | Errores | Cumple (p95 < 2 s y errores < 1 %) |")
    print("|---:|---:|---:|---:|---:|---:|---:|:---:|")
    for vus, a, b in PLATEAUS:
        d = durations.get(vus, [])
        f = failed.get(vus, [])
        if not d:
            continue
        p95 = percentile(d, 0.95)
        err = sum(f) / len(f) if f else 0
        ok = "Sí" if p95 < P95_LIMIT_MS and err < ERROR_LIMIT else "No"
        print(
            f"| {vus:,} | {len(d):,} | {len(d) / (b - a):.0f} | {percentile(d, 0.5):,.0f} ms | {p95:,.0f} ms | "
            f"{percentile(d, 0.99):,.0f} ms | {err * 100:.1f} % | {ok} |".replace(",", " ")
        )

    names = sorted({name for _, name in by_name})
    print()
    print("p95 por endpoint y escalón:")
    print()
    print("| Endpoint | " + " | ".join(f"{v:,} VU".replace(",", " ") for v, _, _ in PLATEAUS) + " |")
    print("|---|" + "---:|" * len(PLATEAUS))
    for name in names:
        cells = [f"{percentile(by_name.get((v, name), []), 0.95):,.0f} ms".replace(",", " ") for v, _, _ in PLATEAUS]
        print(f"| {name} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main(sys.argv[1])

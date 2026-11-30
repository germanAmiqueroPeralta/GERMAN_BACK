"""Informe de la prueba de carga de SICNA a partir de los resultados de k6.

    python tests/quality/aws/informe_carga.py <carpeta-de-resultados>

La carpeta debe tener lo que deja k6 (tests/quality/k6/carga-2000-usuarios.js):
    resumen.json, reparto.json y metricas.csv.gz (o metricas.csv)
y, si la prueba fue en AWS, lo que agrega prueba-carga.ps1:
    plan.json (configuracion y costo estimado) y contenedores.json (conteo en los logs de los contenedores).

Genera en la misma carpeta:
    reparto.png          barras: peticiones atendidas por cada replica (cantidad y %)
    reparto-tiempo.png   peticiones cada 10 s por replica (arriba) y usuarios virtuales (abajo)
    reparto-tiempo.csv   la misma serie en tabla
    informe.md           resumen en espanol para el informe

Solo usa la biblioteca estandar; los PNG necesitan matplotlib (si falta, se omiten y el informe lo indica).
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

VENTANA_S = 10
# Paleta categorica validada (orden fijo, nunca ciclada; ver skill dataviz): azul, naranja, aqua, amarillo,
# magenta, verde. Cubre backend-1..backend-6 (ReplicasBackend admite 2 a 6); validada con
# validate_palette.js --mode light: CVD y vision normal PASS; contraste < 3:1 en 4 tonos, compensado con
# etiquetas directas en las barras y la tabla reparto-tiempo.csv.
COLORES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
REPLICA = re.compile(r"^backend-(\d+)$")
GRIS = "#8c8c8c"
TEXTO = "#191919"
TEXTO_2 = "#666666"


def leer_json(ruta: Path) -> dict | None:
    if not ruta.exists():
        return None
    return json.loads(ruta.read_text(encoding="utf-8"))


def abrir_csv(carpeta: Path):
    gz = carpeta / "metricas.csv.gz"
    if gz.exists():
        return gzip.open(gz, "rt", encoding="utf-8", newline="")
    plano = carpeta / "metricas.csv"
    if plano.exists():
        return open(plano, encoding="utf-8", newline="")
    return None


def etiqueta(extra: str, clave: str) -> str | None:
    for par in (extra or "").split("&"):
        k, _, v = par.partition("=")
        if k == clave:
            return v
    return None


def leer_series(carpeta: Path):
    """Devuelve (conteo_total_por_instancia, serie[ventana][instancia], vus[ventana], t0)."""
    f = abrir_csv(carpeta)
    if f is None:
        return None
    totales: Counter = Counter()
    serie: dict[int, Counter] = defaultdict(Counter)
    vus: dict[int, float] = {}
    filas = []
    t0 = None
    with f:
        for row in csv.DictReader(f):
            nombre = row["metric_name"]
            if nombre not in ("peticiones_por_instancia", "vus"):
                continue
            ts = float(row["timestamp"])
            t0 = ts if t0 is None else min(t0, ts)
            filas.append((nombre, ts, float(row["metric_value"]), row.get("extra_tags", "")))
    if t0 is None:
        return totales, serie, vus, None
    for nombre, ts, valor, extra in filas:
        v = int((ts - t0) // VENTANA_S)
        if nombre == "vus":
            vus[v] = max(vus.get(v, 0), valor)
        else:
            inst = etiqueta(extra, "instancia") or "otros"
            totales[inst] += int(valor)
            serie[v][inst] += int(valor)
    return totales, serie, vus, t0


def orden_instancias(nombres) -> list[str]:
    """backend-1..backend-N en orden numerico (backend-10 despues de backend-9), luego otros nombres, luego 'otros'."""
    nombres = set(nombres)
    replicas = sorted((n for n in nombres if REPLICA.match(n)), key=lambda n: int(REPLICA.match(n).group(1)))
    resto = sorted(n for n in nombres if not REPLICA.match(n) and n != "otros")
    return replicas + resto + (["otros"] if "otros" in nombres else [])


def color_de(nombre: str, orden: list[str]) -> str:
    """El color sigue a la entidad: backend-k usa siempre el tono k (aunque falte otra replica)."""
    if nombre == "otros":
        return GRIS
    m = REPLICA.match(nombre)
    if m and int(m.group(1)) <= len(COLORES):
        return COLORES[int(m.group(1)) - 1]
    if m:
        return GRIS  # mas replicas que tonos validados: no se generan colores nuevos
    sin_otros = [n for n in orden if n != "otros" and not REPLICA.match(n)]
    pos = sin_otros.index(nombre)
    return COLORES[pos] if pos < len(COLORES) else GRIS


def fmt(n: float) -> str:
    return f"{n:,.0f}".replace(",", " ")


def graficos(carpeta: Path, totales: Counter, serie, vus) -> list[str]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return ["matplotlib no esta instalado: no se generaron reparto.png ni reparto-tiempo.png"]

    plt.rcParams.update({
        "font.size": 10, "axes.edgecolor": "#c8c8c8", "axes.labelcolor": TEXTO_2, "xtick.color": TEXTO_2,
        "ytick.color": TEXTO_2, "axes.spines.top": False, "axes.spines.right": False, "text.color": TEXTO,
    })
    orden = orden_instancias(totales.keys())
    total = sum(totales.values()) or 1

    replicas = [n for n in orden if n != "otros"]

    # --- reparto.png: barras con cantidad y porcentaje (el ancho crece con la cantidad de replicas)
    fig, ax = plt.subplots(figsize=(max(7, 1.3 * len(orden) + 2), 4.2), dpi=150)
    xs = range(len(orden))
    valores = [totales[n] for n in orden]
    ax.bar(xs, valores, width=0.55, color=[color_de(n, orden) for n in orden], edgecolor="white", linewidth=2)
    if len(replicas) >= 2:
        # Reparto ideal (1/N del trafico con cabecera X-Instance): referencia para juzgar el balanceo.
        ideal = sum(totales[n] for n in replicas) / len(replicas)
        ax.axhline(ideal, color=TEXTO_2, linewidth=1, linestyle=(0, (4, 3)))
        ax.annotate(f"reparto ideal 1/{len(replicas)}", (len(orden) - 0.5, ideal), ha="right", va="bottom",
                    xytext=(0, 3), textcoords="offset points", fontsize=8, color=TEXTO_2)
    for x, n in zip(xs, orden):
        ax.annotate(f"{fmt(totales[n])}\n{totales[n] * 100 / total:.1f} %", (x, totales[n]), ha="center", va="bottom",
                    xytext=(0, 4), textcoords="offset points", fontsize=10, color=TEXTO)
    ax.set_xticks(list(xs), orden)
    ax.set_ylabel("Peticiones atendidas")
    ax.set_ylim(0, max(valores + [1]) * 1.22)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_title("Reparto de peticiones entre réplicas (cabecera X-Instance)", loc="left", fontsize=12)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: fmt(v)))
    fig.tight_layout()
    fig.savefig(carpeta / "reparto.png")
    plt.close(fig)

    # --- reparto-tiempo.png: peticiones cada 10 s por replica + VUs (graficos separados, sin doble eje)
    ventanas = sorted(set(serie) | set(vus))
    if ventanas:
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6), dpi=150, sharex=True,
                                       gridspec_kw={"height_ratios": [3, 1.2]})
        x = [v * VENTANA_S for v in ventanas]
        for n in orden:
            ax1.plot(x, [serie.get(v, {}).get(n, 0) for v in ventanas], color=color_de(n, orden), linewidth=2, label=n)
        ax1.set_ylabel(f"Peticiones cada {VENTANA_S} s")
        ax1.grid(axis="y", color="#e6e6e6", linewidth=0.8)
        # Leyenda en una fila sobre el grafico (con 4-6 replicas no tapa las lineas).
        ax1.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=min(len(orden), 7), fontsize=9)
        ax1.set_title("Peticiones por réplica a lo largo de la prueba", loc="left", fontsize=12, pad=22)
        ax2.plot(x, [vus.get(v, 0) for v in ventanas], color=TEXTO_2, linewidth=2)
        ax2.set_ylabel("Usuarios virtuales")
        ax2.set_xlabel("Segundos desde el inicio")
        ax2.grid(axis="y", color="#e6e6e6", linewidth=0.8)
        fig.tight_layout()
        fig.savefig(carpeta / "reparto-tiempo.png")
        plt.close(fig)
    return []


def escribir_serie_csv(carpeta: Path, serie, vus, orden) -> None:
    ventanas = sorted(set(serie) | set(vus))
    with open(carpeta / "reparto-tiempo.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["segundo", "vus", *orden])
        for v in ventanas:
            w.writerow([v * VENTANA_S, int(vus.get(v, 0)), *[serie.get(v, {}).get(n, 0) for n in orden]])


def valor(m: dict, metrica: str, clave: str):
    try:
        return m[metrica]["values"][clave]
    except KeyError:
        return None


def ms(v) -> str:
    return "-" if v is None else f"{fmt(v)} ms"


def informe(carpeta: Path) -> None:
    resumen = leer_json(carpeta / "resumen.json") or {}
    reparto = leer_json(carpeta / "reparto.json") or {}
    plan = leer_json(carpeta / "plan.json") or {}
    cont = leer_json(carpeta / "contenedores.json")
    m = resumen.get("metrics", {})

    datos = leer_series(carpeta)
    avisos: list[str] = []
    if datos is None:
        totales = Counter({k: v for k, v in (reparto.get("instancias") or {}).items()})
        if reparto.get("otros"):
            totales["otros"] = reparto["otros"]
        serie, vus = {}, {}
        avisos.append("No se encontro metricas.csv(.gz): sin serie de tiempo; el reparto sale de reparto.json")
    else:
        totales, serie, vus, _ = datos
    orden = orden_instancias(totales.keys())
    avisos += graficos(carpeta, totales, serie, vus)
    if serie:
        escribir_serie_csv(carpeta, serie, vus, orden)

    total = sum(totales.values())
    replicas = [n for n in orden if n != "otros"]
    # Replicas esperadas (plan.json de prueba-carga.ps1) aunque alguna no haya respondido nada.
    esperadas = [r for r in (plan.get("replicas") or []) if isinstance(r, str)]
    sin_trafico = [r for r in esperadas if not totales.get(r)]
    if sin_trafico:
        avisos.append("Réplicas sin ninguna respuesta con X-Instance: " + ", ".join(sin_trafico))
    reqs = valor(m, "http_reqs", "count")
    rate = valor(m, "http_reqs", "rate")
    err = valor(m, "http_req_failed", "rate")
    errf = valor(m, "errores_funcionales", "rate")
    dur = {k: valor(m, "http_req_duration", k) for k in ("avg", "med", "p(90)", "p(95)", "p(99)", "max")}
    duracion_s = (resumen.get("state") or {}).get("testRunDurationMs")
    umbrales = resumen.get("umbrales") or []
    cumple = resumen.get("umbrales_ok")

    L = []
    L.append(f"# Prueba de carga de SICNA — {plan.get('titulo', 'resultados de k6')}")
    L.append("")
    L.append(f"Generado: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    L.append("")
    L.append("## Configuración")
    L.append("")
    L.append("| Parámetro | Valor |")
    L.append("|---|---|")
    filas_plan = [
        ("Destino", plan.get("url")),
        ("Arquitectura", plan.get("arquitectura")),
        ("EC2 de la aplicación", plan.get("instancia_app")),
        ("Réplicas del backend", f"{len(esperadas or replicas)} ({', '.join(esperadas or replicas)})" if (esperadas or replicas) else None),
        ("Modo", plan.get("modo") or reparto.get("modo")),
        ("Usuarios virtuales máximos", plan.get("usuarios") or reparto.get("max_vus")),
        ("Etapas", plan.get("etapas")),
        ("Generador de carga", plan.get("generador")),
        ("Región", plan.get("region")),
        ("Inicio (UTC)", plan.get("inicio_utc")),
        ("Duración medida por k6", f"{duracion_s / 1000:.0f} s" if duracion_s else None),
        ("Mezcla de usuarios", plan.get("mezcla") or "70 % coordinador (padrón, catálogo, estadísticas HIS) · 30 % padre (portal y reclamos)"),
    ]
    for k, v in filas_plan:
        if v not in (None, ""):
            L.append(f"| {k} | {v} |")
    L.append("")
    L.append("## Resultados globales")
    L.append("")
    L.append("| Métrica | Valor |")
    L.append("|---|---|")
    L.append(f"| Peticiones HTTP | {fmt(reqs) if reqs is not None else '-'} ({rate:.1f} req/s) |" if rate else f"| Peticiones HTTP | {reqs} |")
    L.append(f"| Tasa de error HTTP | {err * 100:.2f} % |" if err is not None else "| Tasa de error HTTP | - |")
    L.append(f"| Errores funcionales (no 200 o sin JSON) | {errf * 100:.2f} % |" if errf is not None else "| Errores funcionales | - |")
    L.append(f"| Tiempo de respuesta promedio / mediana | {ms(dur['avg'])} / {ms(dur['med'])} |")
    L.append(f"| p90 / p95 / p99 | {ms(dur['p(90)'])} / {ms(dur['p(95)'])} / {ms(dur['p(99)'])} |")
    L.append(f"| Máximo | {ms(dur['max'])} |")
    L.append("")
    L.append(f"**Umbrales (p95 < 2 000 ms y errores < 1 %): {'CUMPLE' if cumple else 'NO CUMPLE' if cumple is not None else '-'}**")
    L.append("")
    if umbrales:
        L.append("| Métrica | Umbral | Resultado |")
        L.append("|---|---|:---:|")
        for u in sorted(umbrales, key=lambda u: u["metrica"]):
            L.append(f"| `{u['metrica']}` | `{u['umbral']}` | {'OK' if u['ok'] else 'FALLA'} |")
        L.append("")
    L.append("## Reparto entre réplicas del backend")
    L.append("")
    L.append("Cada respuesta se cuenta según su cabecera `X-Instance` (métrica `peticiones_por_instancia` de k6). "
             "`otros` = respuestas sin cabecera (errores 502/504 de CloudFront/ALB o timeouts).")
    L.append("")
    p95i = reparto.get("p95_ms_por_instancia") or {}
    L.append("| Réplica | Peticiones | % | p95 |")
    L.append("|---|---:|---:|---:|")
    for n in orden:
        L.append(f"| {n} | {fmt(totales[n])} | {totales[n] * 100 / (total or 1):.2f} % | {ms(p95i.get(n))} |")
    L.append(f"| **Total** | **{fmt(total)}** | 100 % | |")
    L.append("")
    con_cabecera = sum(totales[n] for n in replicas)
    if len(replicas) >= 2 and con_cabecera:
        ideal = 100 / len(replicas)
        cuotas = {n: totales[n] * 100 / con_cabecera for n in replicas}
        desvio = max(abs(c - ideal) for c in cuotas.values())
        L.append(f"Reparto ideal con {len(replicas)} réplicas: {ideal:.1f} % cada una (sobre las respuestas con `X-Instance`). "
                 f"Mayor desvío: {desvio:.1f} puntos ({min(cuotas.values()):.1f} %–{max(cuotas.values()):.1f} %).")
        L.append("")
    if (carpeta / "reparto.png").exists():
        L.append("![Reparto entre réplicas](reparto.png)")
        L.append("")
    if (carpeta / "reparto-tiempo.png").exists():
        L.append(f"![Peticiones por réplica cada {VENTANA_S} s](reparto-tiempo.png)")
        L.append("")
        L.append(f"Serie en tabla: `reparto-tiempo.csv` (peticiones por réplica cada {VENTANA_S} s y usuarios virtuales).")
        L.append("")
    if cont:
        L.append("## Conteo en los contenedores (evidencia del lado del servidor)")
        L.append("")
        L.append("Líneas de acceso `GET/POST /api…` en `docker logs` de cada contenedor durante la prueba, "
                 "sumando muestras periódicas (incluye los health checks del ALB y de api-lb, unas pocas por minuto).")
        L.append("")
        # contenedores.json: una clave por replica (backend-1..backend-N), '5xx' por replica, 'replicas' y 'nota'.
        nombres_cont = cont.get("replicas") or orden_instancias(k for k in cont if REPLICA.match(k))
        c5 = cont.get("5xx") or {}
        L.append("| Contenedor | Líneas de acceso | Respuestas 5xx |")
        L.append("|---|---:|---:|")
        for n in nombres_cont:
            L.append(f"| {n} | {fmt(cont.get(n, 0))} | {fmt(c5.get(n, 0))} |")
        L.append("")
        if cont.get("nota"):
            L.append(cont["nota"])
            L.append("")
        L.append("Detalle de las muestras y `docker stats`: `contenedores.txt`.")
        L.append("")
    if plan.get("costos"):
        L.append("## Costo estimado de la prueba")
        L.append("")
        L.append("| Concepto | USD |")
        L.append("|---|---:|")
        for c in plan["costos"]:
            L.append(f"| {c['concepto']} | {c['usd']:.2f} |")
        L.append(f"| **Total aproximado** | **{sum(c['usd'] for c in plan['costos']):.2f}** |")
        L.append("")
        L.append("Precios on-demand aproximados de us-east-2; verificar en https://calculator.aws/.")
        L.append("")
    L.append("## Archivos")
    L.append("")
    for nombre, desc in [
        ("resumen.txt", "resumen de k6 en texto"), ("resumen.json", "resumen completo de k6 (todas las métricas)"),
        ("reparto.json", "reparto por réplica calculado por k6"), ("metricas.csv.gz", "todas las muestras de k6 (CSV comprimido)"),
        ("reporte-k6.html", "panel web de k6 exportado (abrir en el navegador)"), ("k6-salida.txt", "salida de consola de k6"),
        ("contenedores.txt", "muestras de logs y docker stats de la EC2 de la aplicación"), ("plan.json", "configuración de la corrida"),
    ]:
        if (carpeta / nombre).exists():
            L.append(f"- `{nombre}`: {desc}")
    L.append("")
    if avisos:
        L.append("## Avisos")
        L.append("")
        L += [f"- {a}" for a in avisos]
        L.append("")
    (carpeta / "informe.md").write_text("\n".join(L), encoding="utf-8")
    print(f"informe.md generado en {carpeta}")
    print("Reparto: " + ", ".join(f"{n}={totales[n]} ({totales[n] * 100 / (total or 1):.1f} %)" for n in orden))
    for a in avisos:
        print("AVISO: " + a)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("uso: python informe_carga.py <carpeta-de-resultados>")
    informe(Path(sys.argv[1]))

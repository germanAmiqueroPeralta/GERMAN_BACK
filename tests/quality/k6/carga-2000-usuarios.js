/**
 * Escenario de calidad: RENDIMIENTO y ESCALABILIDAD.
 *
 * Coordinadores y padres usan SICNA al mismo tiempo: hasta 2 000 usuarios virtuales concurrentes (VU),
 * midiendo tiempo de respuesta, errores y COMO SE REPARTEN las peticiones entre las replicas del backend
 * (cabecera X-Instance: backend-1 .. backend-N en AWS; en local, el nombre del equipo).
 *
 *   coordinador: padron de ninos, catalogo (paquetes, prestaciones, establecimientos),
 *                estadisticas CRED (precalculadas) y controles de un nino.
 *   padre:       portal familiar (sus hijos SICNA + HIS-MINSA) y sus reclamos.
 *   Mezcla: COORDINADORES=N -> los primeros N VU son coordinadores y el resto padres (mezcla real de una
 *   red de salud: 20 coordinadores y 1 980 padres). Sin la variable: 70 % coordinadores / 30 % padres.
 *
 * Solo se usan endpoints de consulta sin limite por usuario (throttle), y se inicia sesion una
 * vez por rol en setup(): el login tiene limite de 10 intentos/min por IP (proteccion ASVS).
 *
 * Modos (variable MODO):
 *   escalones (por defecto)  100 -> 250 -> 500 -> 1 000 -> 1 500 -> 2 000 VU, cada nivel sostenido (~10 min).
 *   directo                  0 -> MAX_VUS en RAMPA_SEG (60 s), sostenido DURACION_SEG (300 s), bajada BAJADA_SEG (30 s).
 *                            Es el modo que usa la prueba en AWS (tests/quality/aws/prueba-carga.ps1).
 *
 * Variables:
 *   BASE_URL / BASE_URLS     backend (por defecto http://127.0.0.1:8000); en AWS, la URL de CloudFront.
 *   MAX_VUS                  usuarios virtuales maximos (2000).
 *   STAFF_USER / STAFF_PASS / GUARDIAN_USER / GUARDIAN_PASS   credenciales (por defecto, las de desarrollo).
 *   STAFF_TOTP_SECRET        clave TOTP (base32) del coordinador si tiene MFA (produccion). Pasarla por el
 *                            ENTORNO del proceso, nunca con -e (quedaria visible en la linea de comandos).
 *   INSTANCIAS               replicas a desglosar en el resumen (por defecto backend-1,backend-2;
 *                            prueba-carga.ps1 pasa backend-1..backend-N segun ReplicasBackend de la pila).
 *   RESULTS_DIR              carpeta de resumen.json, resumen.txt y reparto.json.
 *
 * Ejecutar (con el backend corriendo):
 *   k6 run tests/quality/k6/carga-2000-usuarios.js
 *   k6 run -e MODO=directo -e MAX_VUS=20 -e DURACION_SEG=30 tests/quality/k6/carga-2000-usuarios.js
 *   k6 run -e BASE_URLS=http://127.0.0.1:8000,http://127.0.0.1:8001 tests/quality/k6/carga-2000-usuarios.js  (varias instancias)
 *   Serie de tiempo por replica (cada 10 s):  --out csv=metricas.csv.gz  y  python tests/quality/aws/informe_carga.py
 */
import http from "k6/http";
import crypto from "k6/crypto";
import { check, group, sleep } from "k6";
import { Counter, Rate, Trend } from "k6/metrics";

// Una o varias instancias del backend (separadas por coma): cada VU usa siempre la misma,
// como haria un balanceador de carga con afinidad.
const BASES = (__ENV.BASE_URLS || __ENV.BASE_URL || "http://127.0.0.1:8000")
  .split(",")
  .map((u) => u.trim().replace(/\/+$/, "") + "/api");
const BASE = BASES[0];
const baseOfVu = () => BASES[__VU % BASES.length];
const MAX_VUS = Number(__ENV.MAX_VUS || 2000);
const MODO = (__ENV.MODO || "escalones").toLowerCase();
const RESULTS_DIR = __ENV.RESULTS_DIR || "tests/quality/resultados";
const INSTANCIAS = (__ENV.INSTANCIAS || "backend-1,backend-2").split(",").map((s) => s.trim()).filter(Boolean);

const COORDINADOR = { username: __ENV.STAFF_USER || "coordinador", password: __ENV.STAFF_PASS || "Coord123!" };
const PADRE = { username: __ENV.GUARDIAN_USER || "usuario", password: __ENV.GUARDIAN_PASS || "Usuario123!" };
const STAFF_TOTP_SECRET = (__ENV.STAFF_TOTP_SECRET || "").trim();
const USER_AGENT = "sicna-k6-carga/2.0";

const errores = new Rate("errores_funcionales");
// Reparto del balanceo: una muestra por respuesta, etiquetada con la cabecera X-Instance.
const porInstancia = new Counter("peticiones_por_instancia");
const duracionPorInstancia = new Trend("duracion_por_instancia", true);

const at = (fraction) => Math.max(1, Math.round(MAX_VUS * fraction));
// RAPIDO=1 acorta cada etapa al 10 % (unos 60 s en total) para demostraciones en vivo.
const SPEED = __ENV.RAPIDO ? 0.1 : 1;
const d = (seconds) => `${Math.max(1, Math.round(seconds * SPEED))}s`;

const ESCALONES = {
  carga_progresiva: {
    executor: "ramping-vus",
    startVUs: 0,
    // Escalones: sube y se mantiene en cada nivel para medir donde empieza a degradarse.
    stages: [
      { duration: d(30), target: at(0.05) }, { duration: d(30), target: at(0.05) },   //   100 VU
      { duration: d(30), target: at(0.125) }, { duration: d(30), target: at(0.125) }, //   250 VU
      { duration: d(30), target: at(0.25) }, { duration: d(60), target: at(0.25) },   //   500 VU
      { duration: d(30), target: at(0.5) }, { duration: d(60), target: at(0.5) },     // 1 000 VU
      { duration: d(30), target: at(0.75) }, { duration: d(60), target: at(0.75) },   // 1 500 VU
      { duration: d(30), target: at(1) }, { duration: d(120), target: at(1) },        // 2 000 VU sostenidos
      { duration: d(30), target: 0 },                                                  // bajada
    ],
    gracefulRampDown: "30s",
  },
};

const DIRECTO = {
  carga_directa: {
    executor: "ramping-vus",
    startVUs: 0,
    stages: [
      { duration: `${Number(__ENV.RAMPA_SEG || 60)}s`, target: MAX_VUS },     // subida
      { duration: `${Number(__ENV.DURACION_SEG || 300)}s`, target: MAX_VUS }, // sostenido
      { duration: `${Number(__ENV.BAJADA_SEG || 30)}s`, target: 0 },          // bajada
    ],
    gracefulRampDown: "30s",
  },
};

if (MODO !== "escalones" && MODO !== "directo") throw new Error(`MODO desconocido: ${MODO} (usa escalones o directo)`);

// Submetricas sin umbral real ("count>=0" siempre se cumple): solo para que el resumen traiga el total por replica.
const INFORMATIVOS = ["peticiones_por_instancia", "duracion_por_instancia"];
const submetricas = Object.fromEntries(
  INSTANCIAS.flatMap((i) => [
    [`peticiones_por_instancia{instancia:${i}}`, ["count>=0"]],
    [`duracion_por_instancia{instancia:${i}}`, ["avg>=0"]],
  ]),
);

export const options = {
  scenarios: MODO === "directo" ? DIRECTO : ESCALONES,
  userAgent: USER_AGENT,
  thresholds: {
    // Medidas del escenario de calidad (ver docs): <1 % de errores y p95 < 2 s.
    http_req_failed: ["rate<0.01"],
    errores_funcionales: ["rate<0.01"],
    http_req_duration: ["p(95)<2000"],
    "http_req_duration{rol:coordinador}": ["p(95)<2000"],
    "http_req_duration{rol:padre}": ["p(95)<2000"],
    // Desglose por endpoint (para ver cual se degrada primero).
    ...Object.fromEntries(
      [
        "GET /children",
        "GET /care-packages",
        "GET /care-services",
        "GET /health-facilities",
        "GET /his/stats",
        "GET /child-controls?child_id",
        "GET /portal",
        "GET /portal/claims",
      ].map((name) => [`http_req_duration{name:${name}}`, ["p(95)<2000"]]),
    ),
    ...submetricas,
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

// ------------------------------------------------------------------ X-Instance
function instanciaDe(res) {
  const h = res && res.headers ? res.headers["X-Instance"] || res.headers["x-instance"] : undefined;
  return h ? String(h).trim().slice(0, 64) : "otros";
}

function registrar(res) {
  const instancia = instanciaDe(res);
  porInstancia.add(1, { instancia });
  duracionPorInstancia.add(res.timings.duration, { instancia });
  return instancia;
}

// ------------------------------------------------------------------ TOTP (RFC 6238, igual que src/core/security/totp.py)
function base32Decode(texto) {
  const alfabeto = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const limpio = texto.replace(/[\s=]/g, "").toUpperCase();
  const bytes = [];
  let buffer = 0;
  let bits = 0;
  for (const c of limpio) {
    const v = alfabeto.indexOf(c);
    if (v < 0) throw new Error("STAFF_TOTP_SECRET no es base32 valido");
    buffer = (buffer << 5) | v;
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((buffer >> bits) & 0xff);
    }
  }
  return new Uint8Array(bytes).buffer;
}

function totp(secreto, paso) {
  const contador = new Uint8Array(8);
  let resto = paso;
  for (let i = 7; i >= 0; i--) {
    contador[i] = resto % 256;
    resto = Math.floor(resto / 256);
  }
  const hex = crypto.hmac("sha1", base32Decode(secreto), contador.buffer, "hex");
  const h = [];
  for (let i = 0; i < hex.length; i += 2) h.push(parseInt(hex.substr(i, 2), 16));
  const o = h[h.length - 1] & 0x0f;
  const valor = ((h[o] & 0x7f) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3];
  return String(valor % 1000000).padStart(6, "0");
}

const pasoActual = () => Math.floor(Date.now() / 1000 / 30);

// ------------------------------------------------------------------ sesion
function post(path, body) {
  const res = http.post(`${BASE}${path}`, JSON.stringify(body), {
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    jar: new http.CookieJar(),
    tags: { name: `POST ${path}`, rol: "setup" },
  });
  registrar(res);
  return res;
}

function cookieDeSesion(res) {
  const c = res.cookies.access_token && res.cookies.access_token[0];
  if (!c) throw new Error("La respuesta del login no trae la cookie access_token");
  return c.value;
}

function mensaje(res) {
  try {
    return res.json("msg") || res.json("message") || `HTTP ${res.status}`;
  } catch (_) {
    return `HTTP ${res.status}`;
  }
}

function login(user) {
  const res = post("/auth/login", user);
  if (res.status !== 200) throw new Error(`No se pudo iniciar sesion como ${user.username}: ${res.status} ${mensaje(res)}`);
  const data = res.json("data") || {};
  if (!data.mfa_required) return cookieDeSesion(res);

  // Segundo paso: codigo TOTP. Nunca se imprime la clave ni el codigo.
  if (!STAFF_TOTP_SECRET) {
    throw new Error(`${user.username} tiene verificacion en dos pasos: define STAFF_TOTP_SECRET en el entorno`);
  }
  for (let intento = 1; intento <= 2; intento++) {
    // Si quedan menos de 4 s del periodo de 30 s, se espera al siguiente (el codigo podria vencer en vuelo).
    const restante = 30 - ((Date.now() / 1000) % 30);
    if (restante < 4) sleep(restante + 0.5);
    const paso = pasoActual();
    const r = post("/auth/login/mfa", { mfa_token: data.mfa_token, code: totp(STAFF_TOTP_SECRET, paso) });
    if (r.status === 200) return cookieDeSesion(r);
    // 401 "codigo no valido": el codigo de este periodo ya se uso (el backend no acepta reusar un paso).
    // Se espera al siguiente periodo y se reintenta una sola vez (cada fallo cuenta para el bloqueo de 5).
    if (r.status === 401 && intento === 1 && /codigo/i.test(mensaje(r))) {
      sleep(30 - ((Date.now() / 1000) % 30) + 1);
      continue;
    }
    throw new Error(`Fallo el segundo paso (TOTP) de ${user.username}: ${r.status} ${mensaje(r)}`);
  }
  throw new Error(`No se pudo completar el TOTP de ${user.username}`);
}

export function setup() {
  const staff = login(COORDINADOR);
  const guardian = login(PADRE);
  const children = get("/children", staff, "setup", "setup").json("data") || [];
  return {
    staff,
    guardian,
    childIds: children.slice(0, 200).map((c) => c.id),
  };
}

function get(path, token, rol, name) {
  const res = http.get(`${__VU ? baseOfVu() : BASE}${path}`, {
    headers: { Cookie: `access_token=${token}`, Accept: "application/json" },
    jar: new http.CookieJar(), // cada peticion lleva solo la sesion indicada, sin mezclar roles
    tags: { rol, name },
  });
  registrar(res);
  const ok = check(res, {
    [`${name}: 200`]: (r) => r.status === 200,
    [`${name}: JSON con datos`]: (r) => {
      if (r.status !== 200) return false;
      try {
        return r.json("data") !== undefined;
      } catch (_) {
        return false;
      }
    },
  });
  errores.add(!ok);
  return res;
}

function coordinador(data) {
  group("coordinador", () => {
    get("/children", data.staff, "coordinador", "GET /children");
    sleep(1 + Math.random());
    get("/care-packages", data.staff, "coordinador", "GET /care-packages");
    get("/care-services", data.staff, "coordinador", "GET /care-services");
    get("/health-facilities", data.staff, "coordinador", "GET /health-facilities");
    sleep(1 + Math.random());
    get("/his/stats", data.staff, "coordinador", "GET /his/stats");
    if (data.childIds.length) {
      const childId = data.childIds[Math.floor(Math.random() * data.childIds.length)];
      get(`/child-controls?child_id=${childId}`, data.staff, "coordinador", "GET /child-controls?child_id");
    }
  });
}

function padre(data) {
  group("padre", () => {
    get("/portal", data.guardian, "padre", "GET /portal");
    sleep(1 + Math.random());
    get("/portal/claims", data.guardian, "padre", "GET /portal/claims");
  });
}

// Mezcla de usuarios: COORDINADORES = cantidad exacta de VU coordinadores (los primeros N VU; el resto son
// padres), p. ej. 20 de 2 000 = la proporción real de una red de salud. Sin la variable, 70 % / 30 % (AC03 original).
const COORDINADORES = __ENV.COORDINADORES !== undefined && __ENV.COORDINADORES !== "" ? Number(__ENV.COORDINADORES) : null;
const esCoordinador = () => (COORDINADORES === null ? __VU % 10 < 7 : __VU <= COORDINADORES);

export default function (data) {
  if (esCoordinador()) coordinador(data);
  else padre(data);
  sleep(1 + Math.random() * 2); // tiempo de "lectura" de un usuario real
}

// ------------------------------------------------------------------ resumen
function reparto(m) {
  const total = m.peticiones_por_instancia ? m.peticiones_por_instancia.values.count : 0;
  const conteo = {};
  for (const i of INSTANCIAS) {
    const s = m[`peticiones_por_instancia{instancia:${i}}`];
    conteo[i] = s ? s.values.count : 0;
  }
  const conocidas = Object.values(conteo).reduce((a, b) => a + b, 0);
  const pct = (n) => (total ? Math.round((n * 10000) / total) / 100 : 0);
  const p95 = {};
  for (const i of INSTANCIAS) {
    const s = m[`duracion_por_instancia{instancia:${i}}`];
    p95[i] = s && conteo[i] > 0 ? Math.round(s.values["p(95)"]) : null;
  }
  // Una clave por replica de INSTANCIAS (backend-1..backend-N; prueba-carga.ps1 pasa la N de la pila).
  return {
    ...conteo,
    otros: total - conocidas,
    total,
    porcentaje: {
      ...Object.fromEntries(INSTANCIAS.map((i) => [i, pct(conteo[i])])),
      otros: pct(total - conocidas),
    },
    instancias: conteo,
    p95_ms_por_instancia: p95,
    nota: "Una muestra por respuesta HTTP segun la cabecera X-Instance; 'otros' = respuestas sin la cabecera (p. ej. 502/504 de CloudFront/ALB o timeouts) o de replicas no listadas en INSTANCIAS.",
  };
}

export function handleSummary(summary) {
  const m = summary.metrics;
  const ms = (v) => (v === undefined || v === null ? "-" : `${Math.round(v)} ms`);
  const dur = m.http_req_duration ? m.http_req_duration.values : {};
  const umbrales = Object.entries(m)
    .filter(([name, v]) => v.thresholds && !INFORMATIVOS.some((x) => name.startsWith(x)))
    .flatMap(([name, v]) => Object.entries(v.thresholds).map(([t, r]) => ({ metrica: name, umbral: t, ok: !!r.ok })));
  const cumple = umbrales.every((u) => u.ok);
  const rep = reparto(m);
  rep.modo = MODO;
  rep.max_vus = MAX_VUS;
  rep.umbrales_ok = cumple;

  const lines = [
    "SICNA - Prueba de carga (k6)",
    `Modo: ${MODO} · usuarios virtuales maximos: ${MAX_VUS} · destino: ${BASES.map((b) => b.replace(/\/api$/, "")).join(", ")}`,
    `Peticiones totales: ${m.http_reqs ? m.http_reqs.values.count : 0} (${m.http_reqs ? m.http_reqs.values.rate.toFixed(1) : 0} req/s)`,
    `Errores HTTP: ${m.http_req_failed ? (m.http_req_failed.values.rate * 100).toFixed(2) : "-"} %`,
    `Tiempo de respuesta: promedio ${ms(dur.avg)}, mediana ${ms(dur.med)}, p95 ${ms(dur["p(95)"])}, p99 ${ms(dur["p(99)"])}, max ${ms(dur.max)}`,
    "",
    "Reparto entre replicas (cabecera X-Instance):",
    ...Object.entries(rep.instancias).map(
      ([i, n]) => `  ${i.padEnd(12)} ${String(n).padStart(9)}  (${(rep.total ? (n * 100) / rep.total : 0).toFixed(2)} %)  p95 ${ms(rep.p95_ms_por_instancia[i])}`,
    ),
    `  ${"otros".padEnd(12)} ${String(rep.otros).padStart(9)}  (${rep.porcentaje.otros.toFixed(2)} %)`,
    "",
    `Umbrales: ${cumple ? "CUMPLE" : "NO CUMPLE"}`,
    ...umbrales.map((u) => `  ${u.ok ? "OK   " : "FALLA"} ${u.metrica} ${u.umbral}`),
  ];
  const texto = lines.join("\n") + "\n";
  return {
    stdout: texto,
    [`${RESULTS_DIR}/resumen.json`]: JSON.stringify({ ...summary, umbrales, umbrales_ok: cumple }, null, 2),
    [`${RESULTS_DIR}/resumen.txt`]: texto,
    [`${RESULTS_DIR}/reparto.json`]: JSON.stringify(rep, null, 2),
  };
}

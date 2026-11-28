/**
 * Escenario de calidad: RENDIMIENTO y ESCALABILIDAD.
 *
 * Coordinadores y padres usan SICNA al mismo tiempo: la carga sube progresivamente hasta
 * 2 000 usuarios virtuales concurrentes (VU) y se mantiene, midiendo tiempo de respuesta y errores.
 *
 *   70 % de los VU = coordinador: padron de ninos, catalogo (paquetes, prestaciones,
 *                    establecimientos), estadisticas CRED (precalculadas) y controles de un nino.
 *   30 % de los VU = padre: portal familiar (sus hijos SICNA + HIS-MINSA) y sus reclamos.
 *
 * Solo se usan endpoints de consulta sin limite por usuario (throttle), y se inicia sesion una
 * vez por rol en setup(): el login tiene limite de 10 intentos/min por IP (proteccion ASVS).
 *
 * Ejecutar (con el backend corriendo):
 *   k6 run tests/quality/k6/carga-2000-usuarios.js
 *   k6 run -e BASE_URL=http://127.0.0.1:8000 -e MAX_VUS=500 tests/quality/k6/carga-2000-usuarios.js
 *   k6 run -e BASE_URLS=http://127.0.0.1:8000,http://127.0.0.1:8001 tests/quality/k6/carga-2000-usuarios.js  (varias instancias)
 */
import http from "k6/http";
import { check, group, sleep } from "k6";
import { Rate } from "k6/metrics";

// Una o varias instancias del backend (separadas por coma): cada VU usa siempre la misma,
// como haria un balanceador de carga con afinidad.
const BASES = (__ENV.BASE_URLS || __ENV.BASE_URL || "http://127.0.0.1:8000").split(",").map((u) => u.trim() + "/api");
const BASE = BASES[0];
const baseOfVu = () => BASES[__VU % BASES.length];
const MAX_VUS = Number(__ENV.MAX_VUS || 2000);
const RESULTS_DIR = __ENV.RESULTS_DIR || "tests/quality/resultados";

const COORDINADOR = { username: __ENV.STAFF_USER || "coordinador", password: __ENV.STAFF_PASS || "Coord123!" };
const PADRE = { username: __ENV.GUARDIAN_USER || "usuario", password: __ENV.GUARDIAN_PASS || "Usuario123!" };

const errores = new Rate("errores_funcionales");

const at = (fraction) => Math.max(1, Math.round(MAX_VUS * fraction));
// RAPIDO=1 acorta cada etapa al 10 % (unos 60 s en total) para demostraciones en vivo.
const SPEED = __ENV.RAPIDO ? 0.1 : 1;
const d = (seconds) => `${Math.max(1, Math.round(seconds * SPEED))}s`;

export const options = {
  scenarios: {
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
  },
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
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

function login(user) {
  const res = http.post(`${BASE}/auth/login`, JSON.stringify(user), {
    headers: { "Content-Type": "application/json" },
    jar: new http.CookieJar(),
    tags: { name: "login" },
  });
  if (res.status !== 200) throw new Error(`No se pudo iniciar sesion como ${user.username}: ${res.status} ${res.body}`);
  const cookie = res.cookies.access_token && res.cookies.access_token[0];
  if (!cookie) throw new Error("La respuesta del login no trae la cookie access_token");
  return cookie.value;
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
    headers: { Cookie: `access_token=${token}` },
    jar: new http.CookieJar(), // cada peticion lleva solo la sesion indicada, sin mezclar roles
    tags: { rol, name },
  });
  const ok = check(res, {
    [`${name}: 200`]: (r) => r.status === 200,
    [`${name}: JSON con datos`]: (r) => r.status === 200 && r.json("data") !== undefined,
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

export default function (data) {
  if (__VU % 10 < 7) coordinador(data);
  else padre(data);
  sleep(1 + Math.random() * 2); // tiempo de "lectura" de un usuario real
}

export function handleSummary(summary) {
  const m = summary.metrics;
  const ms = (v) => (v === undefined ? "-" : `${Math.round(v)} ms`);
  const lines = [
    "SICNA - Prueba de carga (k6)",
    `Usuarios virtuales maximos: ${MAX_VUS} · instancias del backend: ${BASES.length}`,
    `Peticiones totales: ${m.http_reqs.values.count} (${m.http_reqs.values.rate.toFixed(1)} req/s)`,
    `Errores HTTP: ${(m.http_req_failed.values.rate * 100).toFixed(2)} %`,
    `Tiempo de respuesta: promedio ${ms(m.http_req_duration.values.avg)}, mediana ${ms(m.http_req_duration.values.med)}, ` +
      `p95 ${ms(m.http_req_duration.values["p(95)"])}, p99 ${ms(m.http_req_duration.values["p(99)"])}, max ${ms(m.http_req_duration.values.max)}`,
    "",
    "Umbrales:",
    ...Object.entries(m)
      .filter(([, v]) => v.thresholds)
      .flatMap(([name, v]) => Object.entries(v.thresholds).map(([t, r]) => `  ${r.ok ? "OK   " : "FALLA"} ${name} ${t}`)),
  ];
  return {
    stdout: lines.join("\n") + "\n",
    [`${RESULTS_DIR}/k6-resumen.json`]: JSON.stringify(summary, null, 2),
    [`${RESULTS_DIR}/k6-resumen.txt`]: lines.join("\n") + "\n",
  };
}

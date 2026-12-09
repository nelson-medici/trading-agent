/**
 * Evidencia medida de lo que el portal dibuja. Nada de "confianza %" a ojo:
 * cada patrón o señal se muestra con lo que rindió de verdad después de costos.
 *
 * Fuente: experimento E23 (preregistrado), números en evidence-e23.json generados por
 * research/e23. Protocolo: engine/docs/prereg-e23-patrones-y-analizar-20261209.md
 */
import e23 from "./evidence-e23.json";

export interface UnitStats {
  n: number;          // casos medidos
  hit: number;        // % con retorno neto > 0
  lo: number;         // IC95 Wilson, límite inferior (%)
  hi: number;         // IC95 Wilson, límite superior (%)
  w: number;          // ganancia media de los ganadores (%)
  l: number;          // pérdida media de los perdedores (%, negativa)
  ev: number;         // EV neto por operación (%), después de costos
  pf: number;         // profit factor neto
  p: number;          // p unilateral (EV <= 0), bootstrap por día
  bh?: boolean;       // sobrevivió Benjamini-Hochberg en desarrollo
  holdout?: boolean;  // pasó además el holdout sellado
}

/**
 * validada     = pasó desarrollo (BH) y holdout.
 * preliminar   = pasó desarrollo, falta holdout o medición prospectiva. No es señal operable.
 * sin_borde    = medida con muestra suficiente y no le gana a los costos.
 * insuficiente = muy pocos casos para decir algo (n < MIN_N).
 * sin_medir    = no hay casos medidos (nunca se midió o no produjo eventos operables).
 */
export type EvidenceStatus = "validada" | "preliminar" | "sin_borde" | "insuficiente" | "sin_medir";

export const MIN_N = 100;

export const E23_META = e23.meta as {
  experiment: string; period: string; holdout: string; costPct: number; symbols: number; timeframes: string;
  nTests: number; passed: string[]; ranAt: string;
  /** Cobertura medida de la banda con tendencia (preregistrada, H3). */
  coverage: { n: number; pct: number; lo: number; hi: number } | null;
  /** Cobertura medida de la banda plana (extensión descriptiva posterior al preregistro). */
  coverageFlat: { n: number; pct: number; lo: number; hi: number } | null;
  scoreIc: { n: number; ic: number; p: number } | null;
};

const UNITS = e23.units as Record<string, UnitStats>;

export function statusOf(s: UnitStats | null | undefined): EvidenceStatus {
  if (!s) return "sin_medir";
  if (!(s.n >= MIN_N)) return "insuficiente";
  if (s.bh && s.ev > 0 && s.pf > 1) return s.holdout ? "validada" : "preliminar";
  return "sin_borde";
}

export function unitStats(unit: string): UnitStats | null {
  return UNITS[unit] ?? null;
}

/** ¿La dirección de la proyección ("up"/"down") mostró ventaja medida? Si no, se dibuja la banda plana. */
export function projectionDirectionHasEdge(direction: "up" | "down" | "flat"): boolean {
  if (direction === "flat") return false;
  const st = statusOf(unitStats(`R:${direction}`));
  return st === "validada" || st === "preliminar";
}

/** E23 midió cripto contra USDT en velas de 1h y 4h. Fuera de eso los números son solo orientativos. */
export function inMeasuredScope(symbol: string, timeframe: string): boolean {
  return /\/USDT$/.test(symbol) && (timeframe === "1h" || timeframe === "4h");
}

export const SCOPE_NOTE = "Estos números se midieron en cripto con velas de 1h y 4h. En este activo o temporalidad son solo orientativos.";

export const chartUnit = (nameEn: string, bias: string) => `P:${nameEn}:${bias}`;
export const candleUnit = (nameEn: string, bias: string) => `V:${nameEn}:${bias}`;

export const STATUS_LABEL: Record<EvidenceStatus, string> = {
  validada: "Ventaja validada",
  preliminar: "Pista preliminar",
  sin_borde: "Sin ventaja medida",
  insuficiente: "Pocos casos",
  sin_medir: "Sin evidencia",
};

/** Un solo color por estado: lo que no tiene ventaja se dibuja gris, sin verde/rojo que sugiera operar. */
export const STATUS_COLOR: Record<EvidenceStatus, string> = {
  validada: "#34d399",
  preliminar: "#fbbf24",
  sin_borde: "#a1a1aa",
  insuficiente: "#71717a",
  sin_medir: "#71717a",
};

const num = (x: number, d: number) => x.toFixed(d).replace(".", ",");
const signed = (x: number, d: number) => `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x), d)}`;

/**
 * "412 casos · acierta 38 % (34–43) · deja −0,21 % por operación · PF 0,83".
 * Con menos de MIN_N casos no se muestran porcentajes: un "acierta 100 %" sobre 1 caso engaña.
 */
export function formatStats(s: UnitStats): string {
  if (!(s.n >= MIN_N)) return `${s.n} caso${s.n === 1 ? "" : "s"} medido${s.n === 1 ? "" : "s"}: muy pocos para sacar una conclusión.`;
  return `${s.n} casos · acierta ${num(s.hit, 0)} % (${num(s.lo, 0)}–${num(s.hi, 0)}) · deja ${signed(s.ev, 2)} % por operación · PF ${isFinite(s.pf) ? num(s.pf, 2) : "∞"}`;
}

export function formatStatsShort(s: UnitStats): string {
  return `n ${s.n} · ${num(s.hit, 0)} % · EV ${signed(s.ev, 2)} %`;
}

export interface Lead {
  id: string;
  title: string;
  detail: string;
  status: EvidenceStatus;
  href: string;
}

/**
 * Pistas que hoy se están midiendo. Ninguna autoriza operar.
 * Fuente: engine/docs/resultados-e19-e19b-20261209.md (sección LAB-1M) y resultados E21, parte B (2026-12-09).
 */
export const LEADS: Lead[] = [
  {
    id: "orb-short-maker",
    title: "Ruptura bajista del rango de apertura (1m), con órdenes maker",
    detail: "Laboratorio 1m: 32 casos, deja +0,12 % por operación con costo maker (PF 2,22). Muy pocos casos: necesita 200 y corrección por pruebas múltiples.",
    status: "insuficiente",
    href: "/scalper",
  },
  {
    id: "ls-ratio-contrarian",
    title: "Ratio long/short de futuros, leído al revés",
    detail: "29 días, 6670 horas: cuando la multitud está cargada de largos, las 4 h siguientes tienden a bajar (IC −0,105, p 0,007). Un solo régimen: falta el test histórico (E22).",
    status: "preliminar",
    href: "/evidence",
  },
];

export type Verdict = "SEÑAL" | "OBSERVAR" | "SIN_SEÑAL";

/** Regla única del veredicto: solo hay señal si algo activo tiene ventaja validada. */
export function verdictFrom(findings: { status: EvidenceStatus; bias: "bullish" | "bearish" | "neutral" }[]): { verdict: Verdict; side: "long" | "short" | null } {
  const valid = findings.filter((f) => f.status === "validada" && f.bias !== "neutral");
  if (valid.length > 0) {
    const longs = valid.filter((f) => f.bias === "bullish").length;
    const shorts = valid.length - longs;
    if (longs > 0 && shorts > 0) return { verdict: "OBSERVAR", side: null };
    return { verdict: "SEÑAL", side: longs > 0 ? "long" : "short" };
  }
  if (findings.some((f) => f.status === "preliminar")) return { verdict: "OBSERVAR", side: null };
  return { verdict: "SIN_SEÑAL", side: null };
}

/** Fila de v_pattern_shadow_stats: patrones que el motor avisó en vivo, resueltos a 12 velas de 1h. */
export interface LiveStat {
  source: string;
  pattern_name: string;
  bias: string;
  n: number;
  wins: number;
  ev_net_pct: number;
  profit_factor: number | null;
  days: number;
}

export const liveKey = (name: string, bias: string) => `${name}|${bias}`;

/** Suma las filas de distintas fuentes para un mismo patrón y sesgo. */
export function indexLiveStats(rows: LiveStat[]): Record<string, { n: number; wins: number; evNetPct: number; days: number }> {
  const out: Record<string, { n: number; wins: number; evNetPct: number; days: number }> = {};
  for (const r of rows) {
    const k = liveKey(r.pattern_name, r.bias);
    const n = Number(r.n), ev = Number(r.ev_net_pct);
    if (!(n > 0) || !isFinite(ev)) continue;
    const cur = out[k] ?? { n: 0, wins: 0, evNetPct: 0, days: 0 };
    const tot = cur.n + n;
    out[k] = { n: tot, wins: cur.wins + Number(r.wins), evNetPct: (cur.evNetPct * cur.n + ev * n) / tot, days: Math.max(cur.days, Number(r.days)) };
  }
  return out;
}

export type LiveIndex = ReturnType<typeof indexLiveStats>;

/** "En vivo (sombra): 32 avisos en 7 días · acierta 31 % · deja −3,16 %" */
export function formatLive(l: { n: number; wins: number; evNetPct: number; days: number }): string {
  return `En vivo (sombra): ${l.n} avisos en ${l.days} día${l.days === 1 ? "" : "s"} · acierta ${num((100 * l.wins) / l.n, 0)} % · deja ${signed(l.evNetPct, 2)} %`;
}

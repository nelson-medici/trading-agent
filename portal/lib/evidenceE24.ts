/**
 * Evidencia medida de la lectura chartista de Analizar (experimento E24, preregistrado).
 * Única fuente de los números de E24 que muestra el portal: evidence-e24.json.
 * Protocolo: engine/docs/prereg-e24-lectura-chartista-20261209.md
 * Resultado: 0 de 16 pruebas pasaron. La lectura es descriptiva y no se usa para operar.
 */
import e24 from "./evidence-e24.json";

export interface MotiveStats {
  id: string; name: string; n: number;
  ic: number | null; p: number | null; ev: number | null; pf: number | null; hit: number | null;
}

export type MotiveKey = keyof typeof e24.motives;

export const E24_META = e24.meta;
export const E24_LEAN = e24.lean;
export const E24_SCENARIOS = e24.scenarios;
export const E24_RETEST = e24.retest;
export const E24_TOUCHES = e24.touches;
const MOTIVES = e24.motives as Record<MotiveKey, MotiveStats>;

/** Muestra mínima para decir que un motivo fue medido. */
export const E24_MIN_N = 100;

/** ¿Pasó alguna prueba de E24? Mientras sea false, la lectura no puede presentarse como validada. */
export const E24_ANY_PASSED = E24_META.passed.length > 0;

/**
 * A qué motivo medido corresponde un renglón de "Por qué". Es el mismo mapeo por texto que usó
 * el programa de medición (research/e24/e24.ts, motiveSigns). `ownTfName` es el nombre de la
 * temporalidad del gráfico ("1 hora", "4 horas", …).
 */
export function motiveKeyOf(text: string, ownTfName: string): MotiveKey | null {
  if (text.startsWith(`Tendencia en ${ownTfName}`)) return "own";
  if (text.startsWith("Tendencia en diario")) return "daily";
  if (text.startsWith("Tendencia en semanal")) return "weekly";
  if (text.startsWith("Tendencia en mensual")) return "monthly";
  if (text.startsWith("Últimas ")) return "slope";
  if (text.startsWith("Estructura:")) return "structure";
  if (text.startsWith("El precio cerró por")) return "break";
  if (text.startsWith("Divergencia")) return "divergence";
  if (text.startsWith("Volumen:")) return "volume";
  if (text.startsWith("El precio está por")) return "poc";
  if (text.startsWith("Patrones activos")) return "patterns";
  if (text.startsWith("Línea de")) return "trendlines";
  return null;
}

export function motiveStats(key: MotiveKey | null): MotiveStats | null {
  return key ? MOTIVES[key] ?? null : null;
}

const pct = (v: number, d = 2) => {
  const r = Number(v.toFixed(d));
  return `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r).toFixed(d).replace(".", ",")} %`;
};
/** Alcance de lo medido, para que ningún número se lea como propio de otro activo o temporalidad. */
export const E24_SCOPE = "cripto, velas de 1 hora y 4 horas";
/** Rótulo de un motivo que E24 no midió (otra temporalidad, otro mercado o una regla posterior a la medición). */
export const NOT_MEASURED = "sin medir";
const int = (v: number) => v.toLocaleString("es-AR");

/** Texto corto de lo medido para un motivo: nunca el acierto solo, siempre con lo que dejó después de costos. */
export function motiveMeasuredText(key: MotiveKey | null): string | null {
  const s = motiveStats(key);
  if (!s) return null;
  if (s.n < E24_MIN_N || s.ev == null || s.hit == null) return NOT_MEASURED;
  return `medido: no anticipó (seguirlo dejó ${pct(s.ev)} neto en ${int(s.n)} casos)`;
}

/**
 * Resultado medido de operar a favor del sesgo, por lado y en conjunto. Los netos por lado son el bruto medido
 * menos el costo; la prueba preregistrada (H2) es la del conjunto.
 */
export function leanMeasuredText(): string {
  const l = E24_LEAN;
  return `Medido (E24, ${E24_SCOPE}, ${int(E24_META.evaluations)} lecturas de 2021 a 2024): operar a favor del sesgo alcista dejó ${pct(l.long.netPct)} por operación después de costos (${int(l.long.n)} casos, con el mercado subiendo ${pct(l.meanReturnAllPct)} en promedio) y a favor del bajista ${pct(l.short.netPct)} (${int(l.short.n)} casos). La prueba es la de los dos juntos: ${pct(l.ev)}, profit factor ${l.pf.toFixed(2).replace(".", ",")}, sin ventaja; el resultado por lado no es una prueba aparte.`;
}

/** Resultado medido de operar los escenarios cuando se activan, en una frase. */
export function scenariosMeasuredText(): string {
  const s = E24_SCENARIOS;
  return `Medido en conjunto, alcistas y bajistas (E24, ${E24_SCOPE}): operar un escenario cuando se activó dejó ${pct(s.ev)} por operación después de costos (ganó el ${s.hit.toFixed(0)} % de ${int(s.n)} casos).`;
}

/** Nota corta para la caja de objetivo del gráfico cuando el objetivo no tiene medición propia. */
export function scenarioShortNote(): string {
  const s = E24_SCENARIOS;
  return `medido en conjunto: gana ${s.hit.toFixed(0)} %, deja ${pct(s.ev)}`;
}

/** Lo medido sobre toques y retesteo de las líneas de tendencia. */
export function trendlineMeasuredText(): string {
  return "Medido (E24, cripto en 1 hora y 4 horas): una línea con más toques o una ruptura con retesteo no anticiparon mejor que las demás.";
}

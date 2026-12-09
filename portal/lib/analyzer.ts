/**
 * Analizador de mercado basado en evidencia. 100 % determinístico, sin IA.
 *
 * Qué cambió respecto de la versión anterior (congelada en research/e23/frozen):
 * antes emitía BUY/SELL con "confianza %" y un "contextual score" armados con pesos a ojo.
 * El experimento E23 midió esas salidas sobre 2021–2024 y los números medidos son los que
 * ahora se muestran. Regla: solo hay SEÑAL si algo que está activo en el gráfico tiene
 * ventaja validada después de costos. Lo demás es contexto descriptivo.
 */
import { detectLevels, type Candle, type PriceLevel } from "./patterns";
import { detectChartPatterns, freshPatterns, type ChartPattern } from "./chartPatterns";
import { detectCandlePatterns } from "./candlePatterns";
import { computeProjection } from "./projection";
import { computeEMA } from "./utils";
import {
  chartUnit, candleUnit, unitStats, statusOf, verdictFrom, projectionDirectionHasEdge, inMeasuredScope, E23_META,
  type EvidenceStatus, type UnitStats, type Verdict,
} from "./evidence";

export type Trend = "alcista" | "bajista" | "lateral";

export interface Finding {
  id: string;
  kind: "chart" | "candle";
  name: string;
  bias: "bullish" | "bearish";
  /** Estado geométrico del dibujo; no dice nada sobre si conviene operar. */
  state: "confirmado" | "en formación";
  unit: string;
  stats: UnitStats | null;
  status: EvidenceStatus;
  pattern?: ChartPattern;
}

export interface ExpectedRange {
  horizon: number;      // velas
  lower: number;
  upper: number;
  /** % de veces que el cierre quedó dentro de la banda, medido en E23 (null = sin medir). */
  measuredCoveragePct: number | null;
}

export interface AnalysisResult {
  timestamp: string;
  symbol: string;
  timeframe: string;
  price: number;

  verdict: Verdict;
  side: "long" | "short" | null;
  headline: string;
  explanation: string;
  /** false = el activo o la temporalidad no son los que se midieron (cripto, 1h y 4h). */
  inScope: boolean;

  context: {
    trend: Trend;
    trendText: string;
    rsi: number;
    atrPct: number;
    volumeRatio: number;
    support: PriceLevel | null;
    resistance: PriceLevel | null;
    range: ExpectedRange | null;
  };

  findings: Finding[];
}

export function rsi(closes: number[], period = 14): number {
  if (closes.length < period + 1) return 50;
  let gains = 0, losses = 0;
  for (let i = closes.length - period; i < closes.length; i++) {
    const diff = closes[i] - closes[i - 1];
    if (diff > 0) gains += diff;
    else losses -= diff;
  }
  if (losses === 0) return 100;
  const rs = (gains / period) / (losses / period);
  return 100 - 100 / (1 + rs);
}

export function atr(candles: Candle[], period = 14): number {
  if (candles.length < period + 1) return 0;
  let atrVal = 0;
  const alpha = 1 / period;
  for (let i = 1; i < candles.length; i++) {
    const tr = Math.max(
      candles[i].high - candles[i].low,
      Math.abs(candles[i].high - candles[i - 1].close),
      Math.abs(candles[i].low - candles[i - 1].close),
    );
    atrVal = i <= period ? atrVal + tr / period : atrVal * (1 - alpha) + tr * alpha;
  }
  return atrVal;
}

/** Cuántas velas hacia atrás se considera "vigente" un patrón chartista. */
export const FRESH_BARS = 30;
/** Patrones de velas: solo la última vela cerrada, igual que en la medición. */
export const CANDLE_BARS = 1;

const TF_SECONDS: Record<string, number> = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800 };

/**
 * Saca la última vela si todavía no cerró. La medición usó solo velas cerradas; una vela a medio
 * formar puede mostrar un patrón que desaparece antes del cierre.
 */
export function closedCandles<T extends { time: number | string }>(candles: T[], timeframe: string, nowMs: number = Date.now()): T[] {
  const sec = TF_SECONDS[timeframe];
  if (!sec || candles.length === 0) return candles;
  const t = candles[candles.length - 1].time;
  const openMs = typeof t === "number" ? t * 1000 : new Date(t).getTime();
  return openMs + sec * 1000 > nowMs ? candles.slice(0, -1) : candles;
}

export function analyzeMarket(candles: Candle[], symbol: string, timeframe: string): AnalysisResult {
  const n = candles.length;
  const price = n > 0 ? candles[n - 1].close : 0;
  const closes = candles.map((c) => c.close);

  // ---------------- Contexto (descriptivo) ----------------
  const last = (arr: (number | null)[]) => arr[n - 1] ?? price;
  const ema20 = last(computeEMA(closes, 20));
  const ema50 = last(computeEMA(closes, 50));
  const ema200 = last(computeEMA(closes, 200));
  let trend: Trend = "lateral";
  let trendText = "Lateral: las medias están cruzadas.";
  if (price > ema50 && ema20 > ema50 && ema50 > ema200) {
    trend = "alcista";
    trendText = "Alcista: precio sobre las medias de 50 y 200, medias ordenadas hacia arriba.";
  } else if (price < ema50 && ema20 < ema50 && ema50 < ema200) {
    trend = "bajista";
    trendText = "Bajista: precio bajo las medias de 50 y 200, medias ordenadas hacia abajo.";
  }

  const rsiVal = rsi(closes, 14);
  const atrVal = atr(candles, 14);
  const atrPct = price > 0 ? (atrVal / price) * 100 : 0;
  const recentVol = n >= 21 ? candles[n - 1].volume ?? 0 : 0;
  const avgVol = n >= 21 ? candles.slice(-21, -1).reduce((s, c) => s + (c.volume ?? 0), 0) / 20 : 0;
  const volumeRatio = avgVol > 0 ? recentVol / avgVol : 1;

  const levels = detectLevels(candles, 5, 0.005, 2, 8);
  const support = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price)[0] ?? null;
  const resistance = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price)[0] ?? null;

  const proj = n >= 20 ? computeProjection(candles, 20, 60) : null;
  // Banda con tendencia solo si la dirección mostró ventaja medida; si no, banda plana alrededor del precio.
  const withTrend = proj ? projectionDirectionHasEdge(proj.direction) : false;
  const range: ExpectedRange | null = proj
    ? withTrend
      ? { horizon: proj.horizon, lower: proj.endLower, upper: proj.endUpper, measuredCoveragePct: E23_META.coverage?.pct ?? null }
      : { horizon: proj.horizon, lower: proj.endFlatLower, upper: proj.endFlatUpper, measuredCoveragePct: E23_META.coverageFlat?.pct ?? null }
    : null;

  // ---------------- Hallazgos activos, cada uno con su medición ----------------
  const findings: Finding[] = [];

  if (n >= 25) {
    for (const p of freshPatterns(detectChartPatterns(candles), candles, FRESH_BARS, 3)) {
      const unit = chartUnit(p.nameEn, p.bias);
      const stats = unitStats(unit);
      findings.push({
        id: `${unit}:${p.lines[0]?.points[0]?.time ?? ""}`,
        kind: "chart", name: p.name, bias: p.bias,
        state: p.status === "confirmed" ? "confirmado" : "en formación",
        unit, stats, status: statusOf(stats), pattern: p,
      });
    }
  }

  if (n >= 10) {
    const seen = new Set<string>();
    for (const cp of detectCandlePatterns(candles, CANDLE_BARS).filter((c) => c.strength >= 2).reverse()) {
      const unit = candleUnit(cp.nameEn, cp.bias);
      if (seen.has(unit)) continue;
      seen.add(unit);
      const stats = unitStats(unit);
      findings.push({
        id: `${unit}:${cp.time}`, kind: "candle", name: cp.name, bias: cp.bias,
        state: "confirmado", unit, stats, status: statusOf(stats),
      });
    }
  }

  // ---------------- Veredicto ----------------
  const { verdict, side } = verdictFrom(findings);
  let headline: string;
  let explanation: string;
  if (verdict === "SEÑAL") {
    headline = side === "long" ? "Señal de compra" : "Señal de venta";
    explanation = "Hay un patrón activo cuya ventaja después de costos fue validada. Mirá su estadística abajo antes de decidir.";
  } else if (verdict === "OBSERVAR") {
    headline = "Para observar";
    explanation = "Hay algo activo con ventaja preliminar o señales validadas que se contradicen. No alcanza para operar.";
  } else {
    headline = "Sin señal";
    explanation = findings.length > 0
      ? "Nada de lo que se ve en el gráfico tiene ventaja medida después de costos. No hay motivo medido para operar."
      : "No hay ningún patrón vigente. No hay motivo medido para operar.";
  }

  return {
    timestamp: new Date().toISOString(),
    symbol, timeframe, price,
    verdict, side, headline, explanation, inScope: inMeasuredScope(symbol, timeframe),
    context: { trend, trendText, rsi: rsiVal, atrPct, volumeRatio, support, resistance, range },
    findings,
  };
}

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
import { detectChartPatterns, listPatterns, type ChartPattern, type PatternPhase } from "./chartPatterns";
import { detectCandlePatterns } from "./candlePatterns";
import { computeProjection } from "./projection";
import { buildDrawing, analysisSwings, readIndicators, readTrendlines, trendlineReasons, type Drawing, type TrendlineRead } from "./chartAnalysis";
import { computeEMA } from "./utils";
import { NOT_MEASURED, leanMeasuredText, motiveKeyOf, motiveMeasuredText, scenarioShortNote, scenariosMeasuredText } from "./evidenceE24";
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
  /** Solo patrones chartistas: formando (sin ruptura todavía) o vigente (rompió hace poco). */
  phase?: PatternPhase;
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

export type Lean = "alcista" | "bajista" | "neutral";

/** Un motivo de la lectura: +1 empuja hacia arriba, −1 hacia abajo, 0 no inclina. */
export interface LeanReason {
  text: string;
  dir: 1 | -1 | 0;
  /** Lo que midió E24 para este tipo de motivo (null si no corresponde a ninguno medido). */
  measured?: string | null;
}

export interface Scenario {
  key: "base" | "alcista" | "bajista";
  title: string;
  /** Qué tiene que pasar para que este escenario esté en juego. */
  trigger: string;
  /** Nivel que activa el escenario (null en el base). */
  triggerPrice: number | null;
  /** Hasta dónde llegaría (null en el base: ahí vale el rango). */
  target: number | null;
  /** De dónde sale el objetivo, en palabras. */
  targetSource: string;
  /** Frecuencia MEDIDA (E23) que respalda el escenario, o null si no hay medición. */
  measuredPct: number | null;
  /** Cómo leer ese número, o por qué no hay. */
  measuredText: string;
}

export interface HigherTimeframe {
  timeframe: string;
  trend: Trend;
  bars: number;
}

/**
 * Proyección: hacia dónde apunta el gráfico según su tendencia, sus temporalidades mayores y sus patrones.
 * Es una lectura chartista. E23 midió las lecturas direccionales del portal y ninguna le ganó a los costos:
 * `validated` es false mientras eso no cambie, y la interfaz lo dice.
 */
export interface Outlook {
  lean: Lean;
  /** Suma de los motivos (positivo = alcista). */
  score: number;
  reasons: LeanReason[];
  higher: HigherTimeframe[];
  scenarios: Scenario[];
  validated: boolean;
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
  outlook: Outlook;
  /** Lo que se dibuja sobre el gráfico: giros, líneas, zonas, Fibonacci, objetivo y camino proyectado. */
  drawing: Drawing;
}

/** Tendencia por orden de medias (20/50/200). Con menos de 200 velas usa solo 20 y 50. */
export function trendOf(closes: number[]): Trend {
  const n = closes.length;
  if (n < 50) return "lateral";
  const price = closes[n - 1];
  const at = (period: number) => computeEMA(closes, period)[n - 1];
  const e20 = at(20), e50 = at(50), e200 = at(200);
  if (e20 == null || e50 == null) return "lateral";
  // Con menos de 200 velas no hay EMA200 (pasa en mensual y en semanales cortos): la tendencia sale de
  // precio, EMA20 y EMA50. Antes se usaba el precio como EMA200 y el resultado era siempre "lateral".
  if (price > e50 && e20 > e50 && (e200 == null || e50 > e200)) return "alcista";
  if (price < e50 && e20 < e50 && (e200 == null || e50 < e200)) return "bajista";
  return "lateral";
}

const TF_NAME: Record<string, string> = { "1m": "1 minuto", "5m": "5 minutos", "15m": "15 minutos", "1h": "1 hora", "4h": "4 horas", "1d": "diario", "1w": "semanal", "1M": "mensual" };
export const tfName = (tf: string) => TF_NAME[tf] ?? tf;

/** Umbral de la lectura: hace falta que los motivos sumen al menos esto hacia un lado. */
export const LEAN_THRESHOLD = 3;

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
/** Tope de patrones chartistas activos que entran al análisis. */
export const MAX_CHART_FINDINGS = 6;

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

const fmtLevel = (v: number) => v.toLocaleString("en", { maximumSignificantDigits: 6 });

export interface HigherInput {
  timeframe: string;
  candles: { close: number }[];
}

/**
 * `higher`: velas cerradas de temporalidades mayores (diario, semanal, mensual) para el contexto.
 * Es opcional: sin eso la lectura usa solo el gráfico actual.
 */
export function analyzeMarket(candles: Candle[], symbol: string, timeframe: string, higher: HigherInput[] = []): AnalysisResult {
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
    // Patrones que se están formando o que rompieron hace poco. Los pasados son historia: los muestra el botón Patrones.
    const active = listPatterns(detectChartPatterns(candles, 40), candles, FRESH_BARS).filter((x) => x.phase !== "pasado").slice(0, MAX_CHART_FINDINGS);
    for (const { p, phase } of active) {
      const unit = chartUnit(p.nameEn, p.bias);
      const stats = unitStats(unit);
      findings.push({
        id: `${unit}:${p.lines[0]?.points[0]?.time ?? ""}:${p.entry ?? ""}`,
        kind: "chart", name: p.name, bias: p.bias,
        state: p.status === "confirmed" ? "confirmado" : "en formación",
        phase, unit, stats, status: statusOf(stats), pattern: p,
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

  // ---------------- Proyección: lectura del gráfico por el gráfico ----------------
  const reasons: LeanReason[] = [];
  let trendlines: TrendlineRead[] = [];
  const dirOf = (t: Trend): 1 | -1 | 0 => (t === "alcista" ? 1 : t === "bajista" ? -1 : 0);
  // E24 midió cripto en 1h y 4h, con la regla de tendencia que exige EMA200. Lo que quede fuera va "sin medir".
  const e24Scope = inMeasuredScope(symbol, timeframe);
  reasons.push({ text: `Tendencia en ${tfName(timeframe)}: ${trend}`, dir: dirOf(trend), measured: n < 200 ? NOT_MEASURED : undefined });
  const higherOut: HigherTimeframe[] = [];
  for (const h of higher) {
    if (h.timeframe === timeframe || h.candles.length < 50) continue;
    const t = trendOf(h.candles.map((c) => c.close));
    higherOut.push({ timeframe: h.timeframe, trend: t, bars: h.candles.length });
    reasons.push({ text: `Tendencia en ${tfName(h.timeframe)}: ${t}`, dir: dirOf(t), measured: h.candles.length < 200 ? NOT_MEASURED : undefined });
  }
  if (proj) {
    const d = proj.direction === "up" ? 1 : proj.direction === "down" ? -1 : 0;
    reasons.push({
      text: d === 0 ? `Últimas ${proj.lookback} velas: sin dirección clara` : `Últimas ${proj.lookback} velas: pendiente ${d > 0 ? "hacia arriba" : "hacia abajo"} (${proj.strength})`,
      dir: d,
    });
  }
  // Indicadores de comportamiento: estructura de giros, ruptura, divergencia de RSI, volumen.
  if (n >= 30) {
    const sw = analysisSwings(candles, atrPct).swings;
    for (const r of readIndicators(candles, sw, atrPct, proj?.volumeUpShare ?? null)) reasons.push({ text: r.text, dir: r.dir });
    // Líneas de tendencia: toques, ruptura, retesteo y ruptura falsa.
    trendlines = readTrendlines(candles, sw, atrPct, proj?.horizon ?? 20);
    for (const r of trendlineReasons(trendlines)) reasons.push(r);
  }
  // Patrones: cada uno empuja hacia su lado; entre todos, como mucho 2 puntos, para que no tapen a la tendencia.
  const chartFindings = findings.filter((f) => f.kind === "chart");
  let patternPush = 0;
  for (const f of chartFindings) patternPush += f.bias === "bullish" ? 1 : -1;
  patternPush = Math.max(-2, Math.min(2, patternPush));
  if (chartFindings.length > 0) {
    const ups = chartFindings.filter((f) => f.bias === "bullish").length;
    const downs = chartFindings.length - ups;
    reasons.push({
      text: `Patrones activos: ${ups} alcista${ups === 1 ? "" : "s"}, ${downs} bajista${downs === 1 ? "" : "s"}`,
      dir: patternPush > 0 ? 1 : patternPush < 0 ? -1 : 0,
    });
  }
  // El motivo "patrones" pesa su empuje real (hasta 2); los demás pesan 1.
  const score = reasons.slice(0, chartFindings.length > 0 ? -1 : undefined).reduce((acc, r) => acc + r.dir, 0) + patternPush;
  const lean: Lean = score >= LEAN_THRESHOLD ? "alcista" : score <= -LEAN_THRESHOLD ? "bajista" : "neutral";

  const scenarios: Scenario[] = [];
  let bullS: Scenario | null = null, bearS: Scenario | null = null;
  let bullEv: number | null = null, bearEv: number | null = null;
  if (proj && price > 0) {
    const flatLo = proj.endFlatLower, flatHi = proj.endFlatUpper;
    const cov = E23_META.coverageFlat?.pct ?? null;
    const outside = cov != null ? 100 - cov : null;
    const resAbove = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price);
    const supBelow = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price);

    scenarios.push({
      key: "base",
      title: "Base: sigue dentro del rango",
      trigger: `El precio no sale del rango en las próximas ${proj.horizon} velas.`,
      triggerPrice: null, target: null,
      targetSource: `Rango por volatilidad reciente: ${fmtLevel(flatLo)} a ${fmtLevel(flatHi)}.`,
      measuredPct: cov,
      measuredText: cov != null
        ? `Medido: el precio terminó dentro de una banda así el ${cov.toFixed(0)} % de las veces.`
        : "Sin medición de esta banda.",
    });

    const side = (up: boolean): Scenario => {
      const pat = chartFindings
        .filter((f) => f.bias === (up ? "bullish" : "bearish") && f.pattern?.target != null && (up ? f.pattern.target > price : f.pattern.target < price)
          // Un objetivo a más de tres veces el rango esperado no entra en las próximas velas: no se proyecta.
          && Math.abs(f.pattern.target - price) <= 3 * Math.abs((up ? flatHi : flatLo) - price))
        .sort((a, b) => Math.abs(a.pattern!.target! - price) - Math.abs(b.pattern!.target! - price))[0];
      const lvl = up ? resAbove : supBelow;
      const band = up ? flatHi : flatLo;
      // Patrón que ya rompió (confirmado): el escenario sigue en juego mientras el precio no vuelva a cruzar la entrada.
      const pEntry = pat?.pattern?.entry ?? null;
      const held = pat != null && pat.pattern!.status === "confirmed" && pEntry != null && (up ? pEntry <= price : pEntry >= price);
      // Patrón formándose: la ruptura es su entrada, si queda entre el precio y el objetivo.
      const pending = pat != null && !held && pEntry != null && (up ? pEntry > price && pEntry < pat.pattern!.target! : pEntry < price && pEntry > pat.pattern!.target!);
      const levelTrigger = lvl[0]?.price ?? band;
      const triggerPrice = held || pending ? pEntry! : levelTrigger;
      // El objetivo del patrón solo se usa si queda más allá del nivel de ruptura.
      const usePat = pat != null && (held || pending || (up ? pat.pattern!.target! > triggerPrice : pat.pattern!.target! < triggerPrice));
      let target: number, targetSource: string;
      if (pat && usePat) {
        target = pat.pattern!.target!;
        targetSource = `Objetivo del patrón ${pat.name}.`;
      } else if (lvl[1]) {
        target = lvl[1].price;
        targetSource = up ? "Siguiente resistencia." : "Siguiente soporte.";
      } else {
        const beyond = up ? Math.max(band, triggerPrice) : Math.min(band, triggerPrice);
        target = beyond === triggerPrice ? triggerPrice * (up ? 1 + atrPct / 100 * 3 : 1 - atrPct / 100 * 3) : beyond;
        targetSource = beyond === triggerPrice ? "Tres veces el movimiento típico de una vela más allá del nivel." : "Borde del rango esperado.";
      }
      const st = pat && usePat && pat.stats && pat.stats.n >= 100 ? pat.stats : null;
      if (up) bullEv = st ? st.ev : null; else bearEv = st ? st.ev : null;
      return {
        key: up ? "alcista" : "bajista",
        title: up ? "Alcista: rompe hacia arriba" : "Bajista: rompe hacia abajo",
        trigger: held
          ? `El precio se mantiene ${up ? "por encima" : "por debajo"} de ${fmtLevel(triggerPrice)}, la ruptura de ${pat!.name}.`
          : `Una vela cierra ${up ? "por encima" : "por debajo"} de ${fmtLevel(triggerPrice)}.`,
        triggerPrice, target, targetSource,
        measuredPct: st ? st.hit : null,
        measuredText: st
          ? `Medido para ${pat!.name}: acertó el ${st.hit.toFixed(0)} % de ${st.n} casos, pero deja ${st.ev > 0 ? "+" : "−"}${Math.abs(st.ev).toFixed(2).replace(".", ",")} % por operación después de costos.`
          : outside != null
            ? `${scenariosMeasuredText()} El precio terminó fuera de la banda el ${outside.toFixed(0)} % de las veces, sumando arriba y abajo.`
            : scenariosMeasuredText(),
      };
    };
    bullS = side(true);
    bearS = side(false);
    scenarios.push(bullS, bearS);
  }

  // En la caja del gráfico el acierto medido nunca va solo: va con lo que dejó después de costos.
  const shortNote = (sc: Scenario, evNet: number | null) => (sc.measuredPct != null && evNet != null
    ? `medido: acierta ${sc.measuredPct.toFixed(0)} %, deja ${evNet > 0 ? "+" : "−"}${Math.abs(evNet).toFixed(2).replace(".", ",")} %`
    : inMeasuredScope(symbol, timeframe) ? scenarioShortNote() : "sin validar");
  const drawing = buildDrawing({
    candles, price, atrPct, levels, horizon: proj?.horizon ?? 20, lean, trendlines,
    bull: bullS ? { triggerPrice: bullS.triggerPrice, target: bullS.target, note: shortNote(bullS, bullEv) } : null,
    bear: bearS ? { triggerPrice: bearS.triggerPrice, target: bearS.target, note: shortNote(bearS, bearEv) } : null,
  });

  if (verdict === "SIN_SEÑAL") {
    headline = lean === "neutral" ? "Lectura: lateral (sin validar)" : `Lectura: sesgo ${lean} (sin validar)`;
    explanation = `Lectura del gráfico, sus temporalidades y sus patrones, sin validar. ${lean === "neutral" ? "" : `${leanMeasuredText()} `}Ninguno de los motivos medidos anticipó el movimiento siguiente${e24Scope ? "" : ", y este gráfico está fuera de lo medido"}: sirve para orientarse, no como señal para operar.`;
  }

  // Cada motivo lleva lo que midió E24 para su tipo. El motivo mensual quedó sin medir.
  const ownTf = tfName(timeframe);
  for (const r of reasons) if (r.measured === undefined) r.measured = e24Scope ? motiveMeasuredText(motiveKeyOf(r.text, ownTf)) : NOT_MEASURED;

  const outlook: Outlook = { lean, score, reasons, higher: higherOut, scenarios, validated: false };

  return {
    timestamp: new Date().toISOString(),
    symbol, timeframe, price,
    verdict, side, headline, explanation, inScope: inMeasuredScope(symbol, timeframe),
    context: { trend, trendText, rsi: rsiVal, atrPct, volumeRatio, support, resistance, range },
    findings,
    outlook,
    drawing,
  };
}

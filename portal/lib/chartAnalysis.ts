/**
 * Dibujo del análisis técnico "a mano", hecho por código: puntos de giro con letras, líneas de
 * tendencia, zonas de soporte y resistencia, retrocesos de Fibonacci, caja de objetivo y el camino
 * proyectado en zigzag. 100 % determinístico y sin velas futuras.
 *
 * Es geometría del gráfico, no una señal: lo que cada elemento rindió cuando se midió va en su etiqueta.
 */
import { computeVolumeProfile, type Candle, type PriceLevel } from "./patterns";

export interface Pt { time: number; value: number }

export interface Swing {
  idx: number;
  time: number;
  price: number;
  kind: "high" | "low";
  /** Letra del giro (A, B, C…), solo en los últimos. */
  label?: string;
}

export interface DrawBox {
  id: string;
  fromTime: number;
  /** null = hasta el borde derecho del gráfico. */
  toTime: number | null;
  top: number;
  bottom: number;
  tone: "support" | "resistance" | "target-up" | "target-down";
  label: string;
  /** Número medido o aclaración, en chico. */
  note?: string;
  dim?: boolean;
}

export interface DrawLine {
  id: string;
  points: Pt[];
  tone: "zigzag" | "trend-up" | "trend-down" | "path-main" | "path-alt";
}

export interface FibLevel { ratio: number; price: number }

export interface Drawing {
  swings: Swing[];
  lines: DrawLine[];
  boxes: DrawBox[];
  fib: { from: Swing; to: Swing; levels: FibLevel[] } | null;
  /** Nivel que activa el escenario hacia el que se inclina la lectura (null si es neutral). */
  breakout: { price: number; up: boolean } | null;
  /** Precio con más volumen negociado en la ventana. */
  poc: number | null;
  /** Movimiento mínimo (en %) que se tomó como giro. */
  swingPct: number;
}

export const toSec = (t: number | string): number => (typeof t === "number" ? t : Math.floor(new Date(t).getTime() / 1000));

/**
 * Zigzag: un giro queda confirmado cuando el precio se da vuelta al menos `minPct` % desde el extremo.
 * El último extremo (todavía sin confirmar) no se devuelve: puede seguir extendiéndose.
 */
export function zigzag(candles: Candle[], minPct: number): Swing[] {
  const n = candles.length;
  if (n < 3 || !(minPct > 0)) return [];
  const out: Swing[] = [];
  let dir = 0; // 1 = subiendo (busca máximo), -1 = bajando (busca mínimo)
  let hiIdx = 0, loIdx = 0;
  for (let i = 1; i < n; i++) {
    if (candles[i].high > candles[hiIdx].high) hiIdx = i;
    if (candles[i].low < candles[loIdx].low) loIdx = i;
    const hi = candles[hiIdx].high, lo = candles[loIdx].low;
    if (dir >= 0 && hiIdx < i && (hi - candles[i].low) / hi * 100 >= minPct && (dir === 1 || hiIdx > loIdx || dir === 0)) {
      if (dir === 0 && loIdx < hiIdx && (hi - lo) / lo * 100 >= minPct) out.push(mk(candles, loIdx, "low"));
      out.push(mk(candles, hiIdx, "high"));
      dir = -1; loIdx = i;
    } else if (dir <= 0 && loIdx < i && (candles[i].high - lo) / lo * 100 >= minPct && (dir === -1 || loIdx > hiIdx || dir === 0)) {
      if (dir === 0 && hiIdx < loIdx && (hi - lo) / hi * 100 >= minPct) out.push(mk(candles, hiIdx, "high"));
      out.push(mk(candles, loIdx, "low"));
      dir = 1; hiIdx = i;
    }
  }
  return out;
}

function mk(candles: Candle[], idx: number, kind: "high" | "low"): Swing {
  return { idx, time: toSec(candles[idx].time), price: kind === "high" ? candles[idx].high : candles[idx].low, kind };
}

/** Sube el umbral hasta que queden como mucho `maxSwings` giros: los que se ven a simple vista. */
export function majorSwings(candles: Candle[], atrPct: number, maxSwings = 9): { swings: Swing[]; pct: number } {
  let pct = Math.max(atrPct * 3, 0.2);
  let swings = zigzag(candles, pct);
  for (let k = 0; k < 30 && swings.length > maxSwings; k++) {
    pct *= 1.3;
    swings = zigzag(candles, pct);
  }
  return { swings, pct };
}

/** Velas recientes sobre las que se marcan los giros: lo que se ve en pantalla al abrir el gráfico. */
export const SWING_WINDOW = 220;

/** Giros principales de las últimas SWING_WINDOW velas, con índices referidos al arreglo completo. */
export function analysisSwings(candles: Candle[], atrPct: number): { swings: Swing[]; pct: number } {
  const off = Math.max(0, candles.length - SWING_WINDOW);
  const r = majorSwings(off > 0 ? candles.slice(off) : candles, atrPct);
  return { swings: r.swings.map((s) => ({ ...s, idx: s.idx + off })), pct: r.pct };
}

export const FIB_RATIOS = [0.382, 0.5, 0.618, 0.786];

/** Camino en zigzag del precio actual al objetivo: impulso, retroceso, impulso, retroceso, objetivo. */
export function zigzagPath(price: number, target: number, t0: number, step: number, horizon: number): Pt[] {
  const stops: [number, number][] = [[0.2, 0.45], [0.35, 0.25], [0.6, 0.8], [0.75, 0.6], [1, 1]];
  const pts: Pt[] = [{ time: t0, value: price }];
  let lastBar = 0;
  for (const [ft, fp] of stops) {
    const bar = Math.max(lastBar + 1, Math.round(ft * horizon));
    lastBar = bar;
    pts.push({ time: t0 + step * bar, value: price + (target - price) * fp });
  }
  return pts;
}

export interface DrawingInput {
  candles: Candle[];
  price: number;
  atrPct: number;
  levels: PriceLevel[];
  horizon: number;
  lean: "alcista" | "bajista" | "neutral";
  bull: { triggerPrice: number | null; target: number | null; note: string } | null;
  bear: { triggerPrice: number | null; target: number | null; note: string } | null;
}

export function buildDrawing(inp: DrawingInput): Drawing {
  const { candles, price, atrPct, levels, horizon, lean, bull, bear } = inp;
  const n = candles.length;
  const empty: Drawing = { swings: [], lines: [], boxes: [], fib: null, breakout: null, poc: null, swingPct: 0 };
  if (n < 30 || !(price > 0)) return empty;

  const t0 = toSec(candles[n - 1].time);
  const step = Math.max(1, t0 - toSec(candles[n - 2].time));
  const tEnd = t0 + step * horizon;
  const atrAbs = (atrPct / 100) * price;

  // --- Giros con letras ---
  const { swings: all, pct } = analysisSwings(candles, atrPct);
  const swings = all.slice(-6).map((s, i) => ({ ...s, label: String.fromCharCode(65 + i) }));
  const lines: DrawLine[] = [];
  if (swings.length >= 1) {
    const pts = swings.map((s) => ({ time: s.time, value: s.price }));
    // Último tramo, todavía sin confirmar: del último giro al extremo que el precio marcó después.
    const lastSw = swings[swings.length - 1];
    let ext = -1;
    for (let i = lastSw.idx + 1; i < n; i++) {
      if (ext < 0 || (lastSw.kind === "high" ? candles[i].low < candles[ext].low : candles[i].high > candles[ext].high)) ext = i;
    }
    if (ext > 0) pts.push({ time: toSec(candles[ext].time), value: lastSw.kind === "high" ? candles[ext].low : candles[ext].high });
    if (pts.length >= 2) lines.push({ id: "zigzag", tone: "zigzag", points: pts });
  }

  // --- Líneas de tendencia: por los dos últimos mínimos y por los dos últimos máximos, extendidas al futuro ---
  // Solo se dibuja la línea que el precio todavía respeta: la de mínimos si está por encima, la de máximos si está por debajo.
  const ext = (a: Swing, b: Swing, asSupport: boolean): Pt[] => {
    const slope = (b.price - a.price) / (b.idx - a.idx);
    const nowVal = b.price + slope * (n - 1 - b.idx);
    if (asSupport ? price < nowVal : price > nowVal) return [];
    // Una línea lejos del precio no dice nada de las próximas velas y aplasta la escala.
    if (Math.abs(nowVal - price) > 6 * atrAbs) return [];
    const endVal = b.price + slope * (n - 1 - b.idx + horizon);
    return endVal > 0 ? [{ time: a.time, value: a.price }, { time: b.time, value: b.price }, { time: tEnd, value: endVal }] : [];
  };
  const lows = all.filter((s) => s.kind === "low").slice(-2);
  const highs = all.filter((s) => s.kind === "high").slice(-2);
  if (lows.length === 2) {
    const pts = ext(lows[0], lows[1], true);
    if (pts.length) lines.push({ id: "trend-lows", tone: lows[1].price >= lows[0].price ? "trend-up" : "trend-down", points: pts });
  }
  if (highs.length === 2) {
    const pts = ext(highs[0], highs[1], false);
    if (pts.length) lines.push({ id: "trend-highs", tone: highs[1].price >= highs[0].price ? "trend-up" : "trend-down", points: pts });
  }

  // --- Fibonacci sobre el tramo más grande entre giros ---
  let fib: Drawing["fib"] = null;
  let best = 0;
  for (let i = 1; i < all.length; i++) {
    const move = Math.abs(all[i].price - all[i - 1].price);
    if (move > best) {
      best = move;
      const from = all[i - 1], to = all[i];
      fib = { from, to, levels: FIB_RATIOS.map((r) => ({ ratio: r, price: to.price + (from.price - to.price) * r })) };
    }
  }

  // --- Zonas: dos soportes abajo y dos resistencias arriba ---
  const half = Math.max(atrAbs * 0.35, price * 0.001);
  const zoneFrom = toSec(candles[Math.max(0, n - 1 - Math.min(n - 1, 160))].time);
  const boxes: DrawBox[] = [];
  const sup = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price).slice(0, 2);
  const res = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price).slice(0, 2);
  sup.forEach((l, i) => boxes.push({
    id: `sup-${i}`, fromTime: zoneFrom, toTime: null, top: l.price + half, bottom: l.price - half, tone: "support",
    label: i === 0 ? "Soporte" : "Soporte mayor", note: `${l.touches} toques`,
  }));
  res.forEach((l, i) => boxes.push({
    id: `res-${i}`, fromTime: zoneFrom, toTime: null, top: l.price + half, bottom: l.price - half, tone: "resistance",
    label: i === 0 ? "Resistencia" : "Resistencia mayor", note: `${l.touches} toques`,
  }));

  // --- Caminos proyectados y cajas de objetivo ---
  const boxFrom = t0 + step * Math.max(1, Math.round(horizon * 0.6));
  const addSide = (s: DrawingInput["bull"], up: boolean, main: boolean) => {
    if (!s || s.target == null) return;
    if (up ? s.target <= price : s.target >= price) return;
    lines.push({ id: up ? "path-up" : "path-down", tone: main ? "path-main" : "path-alt", points: zigzagPath(price, s.target, t0, step, horizon) });
    boxes.push({
      id: up ? "target-up" : "target-down", fromTime: boxFrom, toTime: tEnd,
      top: s.target + half, bottom: s.target - half, tone: up ? "target-up" : "target-down",
      label: up ? "Objetivo alcista" : "Objetivo bajista", note: s.note, dim: !main,
    });
  };
  addSide(bull, true, lean === "alcista");
  addSide(bear, false, lean === "bajista");

  const toward = lean === "alcista" ? bull : lean === "bajista" ? bear : null;
  const breakout = toward?.triggerPrice != null ? { price: toward.triggerPrice, up: lean === "alcista" } : null;

  return { swings, lines, boxes, fib, breakout, poc: pointOfControl(candles), swingPct: pct };
}

// ------------------------------------------------------------------
// Indicadores que explican el comportamiento: estructura, divergencia de RSI, volumen
// ------------------------------------------------------------------

export interface IndicatorRead {
  key: "estructura" | "ruptura" | "divergencia" | "volumen" | "poc";
  text: string;
  dir: 1 | -1 | 0;
}

/** RSI de Wilder para cada vela (null hasta tener `period` velas). */
export function rsiSeries(closes: number[], period = 14): (number | null)[] {
  const out: (number | null)[] = new Array(closes.length).fill(null);
  if (closes.length <= period) return out;
  let g = 0, l = 0;
  for (let i = 1; i <= period; i++) {
    const d = closes[i] - closes[i - 1];
    if (d > 0) g += d; else l -= d;
  }
  g /= period; l /= period;
  out[period] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
  for (let i = period + 1; i < closes.length; i++) {
    const d = closes[i] - closes[i - 1];
    g = (g * (period - 1) + Math.max(d, 0)) / period;
    l = (l * (period - 1) + Math.max(-d, 0)) / period;
    out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
  }
  return out;
}

/** Precio con más volumen negociado en la ventana (POC). */
export function pointOfControl(candles: Candle[]): number | null {
  if (candles.length < 10) return null;
  const poc = computeVolumeProfile(candles, 24).find((b) => b.isPOC);
  return poc ? poc.priceLevel : null;
}

export function readIndicators(candles: Candle[], swings: Swing[], atrPct: number, volumeUpShare: number | null): IndicatorRead[] {
  const out: IndicatorRead[] = [];
  const n = candles.length;
  if (n < 30) return out;
  const price = candles[n - 1].close;
  const highs = swings.filter((s) => s.kind === "high").slice(-2);
  const lows = swings.filter((s) => s.kind === "low").slice(-2);

  // Estructura: máximos y mínimos crecientes o decrecientes
  if (highs.length === 2 && lows.length === 2) {
    const hh = highs[1].price > highs[0].price, hl = lows[1].price > lows[0].price;
    if (hh && hl) out.push({ key: "estructura", text: "Estructura: máximos y mínimos cada vez más altos", dir: 1 });
    else if (!hh && !hl) out.push({ key: "estructura", text: "Estructura: máximos y mínimos cada vez más bajos", dir: -1 });
    else out.push({ key: "estructura", text: hh ? "Estructura: se abre (máximos más altos, mínimos más bajos)" : "Estructura: se comprime (máximos más bajos, mínimos más altos)", dir: 0 });
  }

  // Ruptura de estructura: el cierre ya pasó el último máximo o mínimo marcado
  const lastHigh = highs[highs.length - 1], lastLow = lows[lows.length - 1];
  if (lastHigh && price > lastHigh.price) out.push({ key: "ruptura", text: "El precio cerró por encima del último máximo marcado", dir: 1 });
  else if (lastLow && price < lastLow.price) out.push({ key: "ruptura", text: "El precio cerró por debajo del último mínimo marcado", dir: -1 });

  // Divergencia de RSI entre los dos últimos mínimos o máximos
  const rs = rsiSeries(candles.map((c) => c.close));
  const last = swings[swings.length - 1];
  if (last?.kind === "low" && lows.length === 2) {
    const a = rs[lows[0].idx], b = rs[lows[1].idx];
    if (a != null && b != null && lows[1].price < lows[0].price && b > a + 2) out.push({ key: "divergencia", text: "Divergencia alcista de RSI: mínimo más bajo en precio, más alto en RSI", dir: 1 });
  } else if (last?.kind === "high" && highs.length === 2) {
    const a = rs[highs[0].idx], b = rs[highs[1].idx];
    if (a != null && b != null && highs[1].price > highs[0].price && b < a - 2) out.push({ key: "divergencia", text: "Divergencia bajista de RSI: máximo más alto en precio, más bajo en RSI", dir: -1 });
  }

  // Volumen: en qué velas se negoció más
  if (volumeUpShare != null) {
    if (volumeUpShare >= 0.56) out.push({ key: "volumen", text: `Volumen: el ${(volumeUpShare * 100).toFixed(0)} % se negoció en velas que subieron`, dir: 1 });
    else if (volumeUpShare <= 0.44) out.push({ key: "volumen", text: `Volumen: el ${((1 - volumeUpShare) * 100).toFixed(0)} % se negoció en velas que bajaron`, dir: -1 });
  }

  // Posición contra el precio más negociado
  const poc = pointOfControl(candles);
  const atrAbs = (atrPct / 100) * price;
  if (poc != null && atrAbs > 0) {
    if (price > poc + atrAbs) out.push({ key: "poc", text: "El precio está por encima de la zona con más volumen negociado", dir: 1 });
    else if (price < poc - atrAbs) out.push({ key: "poc", text: "El precio está por debajo de la zona con más volumen negociado", dir: -1 });
  }
  return out;
}

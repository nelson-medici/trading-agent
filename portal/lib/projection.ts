/**
 * Proyección de precio: continuación de la tendencia reciente + rango esperado.
 *
 * No es un pronóstico de un camino exacto. Son tres curvas:
 *   - central: hacia dónde va el precio SI la tendencia de las últimas velas sigue igual.
 *     La tendencia se mide con una regresión del log-precio ponderada por volumen
 *     (las velas con más volumen pesan más) y se achica según qué tan limpia es (R²):
 *     una tendencia ruidosa proyecta casi plano.
 *   - superior / inferior: rango donde el precio termina ~2 de cada 3 veces (±1σ),
 *     según la volatilidad reciente. Se abre con el tiempo (σ·√velas).
 */

export interface ProjectionInput {
  time: number | string;
  close: number;
  volume?: number;
}

export interface Projection {
  horizon: number;                 // velas proyectadas
  lookback: number;                // velas usadas para medir la tendencia
  central: { time: number; value: number }[];
  upper: { time: number; value: number }[];
  lower: { time: number; value: number }[];
  trendPctPerBar: number;          // pendiente usada (ya achicada por R²), % por vela
  r2: number;                      // 0..1 qué tan limpia es la tendencia
  sigmaPctPerBar: number;          // volatilidad por vela, %
  volumeUpShare: number;           // 0..1 fracción del volumen en velas alcistas
  direction: "up" | "down" | "flat";
  strength: "clara" | "moderada" | "débil";
  endCentral: number;
  endUpper: number;
  endLower: number;
  /** Banda sin tendencia: centrada en el último cierre (±σ·√velas). Es la que se dibuja cuando la dirección no tiene ventaja medida. */
  flatUpper: { time: number; value: number }[];
  flatLower: { time: number; value: number }[];
  endFlatUpper: number;
  endFlatLower: number;
}

function toSec(t: number | string): number {
  return typeof t === "number" ? t : Math.floor(new Date(t).getTime() / 1000);
}

export function computeProjection(
  candles: ProjectionInput[],
  horizon = 20,
  lookback = 60,
): Projection | null {
  const n = Math.min(lookback, candles.length);
  if (n < 20) return null;
  const win = candles.slice(-n);
  const last = win[n - 1];
  if (!(last.close > 0)) return null;

  // Regresión lineal ponderada por volumen: log(close) ~ a + b·i
  const y = win.map((c) => Math.log(c.close));
  const totalVol = win.reduce((s, c) => s + Math.max(c.volume ?? 0, 0), 0);
  const w = win.map((c) => (totalVol > 0 ? Math.max(c.volume ?? 0, 0) / totalVol : 1 / n));
  const mx = w.reduce((s, wi, i) => s + wi * i, 0);
  const my = w.reduce((s, wi, i) => s + wi * y[i], 0);
  let sxx = 0, sxy = 0, syy = 0;
  for (let i = 0; i < n; i++) {
    sxx += w[i] * (i - mx) ** 2;
    sxy += w[i] * (i - mx) * (y[i] - my);
    syy += w[i] * (y[i] - my) ** 2;
  }
  const slope = sxx > 0 ? sxy / sxx : 0;
  const r2 = sxx > 0 && syy > 0 ? Math.min(1, (sxy * sxy) / (sxx * syy)) : 0;
  const effSlope = slope * r2; // tendencia ruidosa → proyección casi plana

  // Volatilidad por vela (desvío de los retornos logarítmicos)
  const rets: number[] = [];
  for (let i = 1; i < n; i++) rets.push(y[i] - y[i - 1]);
  const mr = rets.reduce((s, r) => s + r, 0) / rets.length;
  const sigma = Math.sqrt(rets.reduce((s, r) => s + (r - mr) ** 2, 0) / Math.max(1, rets.length - 1));

  // Volumen: qué parte se negoció en velas que cerraron arriba de la anterior
  let upVol = 0, allVol = 0;
  for (let i = 1; i < n; i++) {
    const v = Math.max(win[i].volume ?? 0, 0);
    allVol += v;
    if (win[i].close > win[i - 1].close) upVol += v;
  }
  const volumeUpShare = allVol > 0 ? upVol / allVol : 0.5;

  const t0 = toSec(last.time);
  const step = Math.max(1, t0 - toSec(win[n - 2].time));
  const central = [{ time: t0, value: last.close }];
  const upper = [{ time: t0, value: last.close }];
  const lower = [{ time: t0, value: last.close }];
  const flatUpper = [{ time: t0, value: last.close }];
  const flatLower = [{ time: t0, value: last.close }];
  for (let h = 1; h <= horizon; h++) {
    const mid = last.close * Math.exp(effSlope * h);
    const band = sigma * Math.sqrt(h);
    const time = t0 + step * h;
    central.push({ time, value: mid });
    upper.push({ time, value: mid * Math.exp(band) });
    lower.push({ time, value: mid * Math.exp(-band) });
    flatUpper.push({ time, value: last.close * Math.exp(band) });
    flatLower.push({ time, value: last.close * Math.exp(-band) });
  }

  // "Plano" si el movimiento proyectado es menor que un cuarto del rango esperado
  const movePct = (Math.exp(effSlope * horizon) - 1) * 100;
  const rangePct = (Math.exp(sigma * Math.sqrt(horizon)) - 1) * 100;
  const direction = Math.abs(movePct) < rangePct * 0.25 ? "flat" : movePct > 0 ? "up" : "down";
  const strength = r2 >= 0.6 ? "clara" : r2 >= 0.3 ? "moderada" : "débil";

  return {
    horizon, lookback: n, central, upper, lower,
    trendPctPerBar: (Math.exp(effSlope) - 1) * 100,
    r2, sigmaPctPerBar: sigma * 100, volumeUpShare, direction, strength,
    endCentral: central[horizon].value, endUpper: upper[horizon].value, endLower: lower[horizon].value,
    flatUpper, flatLower, endFlatUpper: flatUpper[horizon].value, endFlatLower: flatLower[horizon].value,
  };
}

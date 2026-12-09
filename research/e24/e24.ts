// E24 — ¿Qué motivos de la lectura chartista anticipan el movimiento?
// Preregistro: engine/docs/prereg-e24-lectura-chartista-20261209.md (versión 2, 16 pruebas).
// Mide SIN MODIFICAR analyzeMarket del portal (archivos fijados por sha256 en el preregistro).
// Corre en navegador (Binance público, mismo origen) o en node/vitest (datos inyectados).
import { analyzeMarket, atr } from "../../portal/lib/analyzer";

type C = { time: number; open: number; high: number; low: number; close: number; volume: number };
type H = { close: number; closeMs: number };

/** Una evaluación: una vela de un símbolo y temporalidad, con todo lo que predijo y lo que pasó después. */
export interface Rec {
  sym: string; tf: string; t: number;      // t = apertura de la vela evaluada (s)
  day: number;                              // día UTC del cierre de la vela evaluada (bloque del bootstrap)
  r: number;                                // retorno de referencia: apertura i+1 → cierre i+20
  m: number[];                              // 12 motivos: signo (+1, −1, 0 = neutro o ausente)
  lean: number;                             // +1 alcista, −1 bajista, 0 neutral
  h3: number[];                             // retornos netos de los escenarios activados (0, 1 o 2)
  h4: [number, number][];                   // [grupo (1 = retesteo, 0 = ruptura), retorno firmado]
  h5: [number, number][];                   // [toques, retorno firmado a favor de la línea]
}

const E: any = {};
E.SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK", "AVAX", "LTC"];
E.DL_FROM = Date.UTC(2020, 9, 1);          // margen para la ventana de 500 velas de 4h antes de 2021-03
E.DEV_FROM = Date.UTC(2021, 2, 1);
E.DEV_END = Date.UTC(2024, 6, 1);          // exclusivo. Nada posterior se descarga: el holdout sigue sellado.
E.COST = 0.0025; E.W = 500; E.HZ = 20; E.STEP = 20; E.MIN_N = 100; E.REPS = 2000; E.Q = 0.05;
E.TF_SEC = { "1h": 3600, "4h": 14400 };
E.HIGHER = ["1d", "1w", "1M"];
E.MOTIVES = ["tendencia propia", "tendencia diaria", "tendencia semanal", "tendencia mensual", "pendiente 60 velas", "estructura de giros",
  "ruptura del último giro", "divergencia RSI", "reparto de volumen", "posición vs más negociado", "empuje de patrones", "líneas de tendencia"];
E.data = {}; E.higher = {}; E.recs = [] as Rec[]; E.status = {}; E.holdoutAccess = [];

// ---------------------------------------------------------------- datos
E.fetchKlines = async function (sym: string, interval: string, from: number, to: number): Promise<any[]> {
  if (to > E.DEV_END) throw new Error("holdout sellado: no se descarga nada posterior a " + new Date(E.DEV_END).toISOString());
  const out: any[] = []; let s = from;
  while (s < to) {
    let r: any, tries = 0;
    while (true) {
      try { r = await fetch(`${E.BASE || ""}/api/v3/klines?symbol=${sym}USDT&interval=${interval}&startTime=${s}&endTime=${to - 1}&limit=1000`); if (r.status === 200) break; } catch (e) {}
      if (++tries > 6) throw new Error("fetch fail " + sym + " " + interval);
      await new Promise((z) => setTimeout(z, 2000 * tries));
    }
    const k = await r.json(); if (!k.length) break;
    for (const x of k) if (x[6] < to) out.push(x);   // solo velas que cerraron dentro del período de desarrollo
    s = k[k.length - 1][6] + 1;
    if (k.length < 1000) break;
  }
  return out;
};
E.download = async function () {
  E.status = { dl: 0, err: [], dlOk: false };
  await Promise.all(E.SYMS.map(async (s: string) => {
    try {
      const h1 = await E.fetchKlines(s, "1h", E.DL_FROM, E.DEV_END);
      E.data[s] = h1.map((x: any) => ({ time: x[0] / 1000, open: +x[1], high: +x[2], low: +x[3], close: +x[4], volume: +x[5] }));
      E.higher[s] = {};
      for (const h of E.HIGHER) {
        const k = await E.fetchKlines(s, h, Date.UTC(2017, 0, 1), E.DEV_END);
        E.higher[s][h] = k.map((x: any) => ({ close: +x[4], closeMs: x[6] + 1 }));
      }
    } catch (e) { E.status.err.push(String(e)); }
    E.status.dl++;
  }));
  E.status.dlOk = E.status.err.length === 0;
};
E.agg4h = function (h1: C[]): C[] {
  const out: C[] = []; let cur: C | null = null, cnt = 0;
  for (const c of h1) {
    const b = Math.floor(c.time / 14400) * 14400;
    if (!cur || cur.time !== b) { if (cur && cnt === 4) out.push(cur); cur = { time: b, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume }; cnt = 1; }
    else { cur.high = Math.max(cur.high, c.high); cur.low = Math.min(cur.low, c.low); cur.close = c.close; cur.volume += c.volume; cnt++; }
  }
  if (cur && cnt === 4) out.push(cur);
  return out;
};

// ---------------------------------------------------------------- una evaluación
const TF_LABEL: Record<string, string> = { "1h": "1 hora", "4h": "4 horas" };

/** Signo de cada uno de los 12 motivos, identificados por el prefijo de su texto en outlook.reasons. */
E.motiveSigns = function (reasons: { text: string; dir: number }[], tf: string): number[] {
  const m = new Array(12).fill(0);
  const lines: number[] = [];
  for (const r of reasons) {
    const t = r.text;
    if (t.startsWith(`Tendencia en ${TF_LABEL[tf]}`)) m[0] = r.dir;
    else if (t.startsWith("Tendencia en diario")) m[1] = r.dir;
    else if (t.startsWith("Tendencia en semanal")) m[2] = r.dir;
    else if (t.startsWith("Tendencia en mensual")) m[3] = r.dir;
    else if (t.startsWith("Últimas ")) m[4] = r.dir;
    else if (t.startsWith("Estructura:")) m[5] = r.dir;
    else if (t.startsWith("El precio cerró por")) m[6] = r.dir;
    else if (t.startsWith("Divergencia")) m[7] = r.dir;
    else if (t.startsWith("Volumen:")) m[8] = r.dir;
    else if (t.startsWith("El precio está por")) m[9] = r.dir;
    else if (t.startsWith("Patrones activos")) m[10] = r.dir;
    else if (t.startsWith("Línea de")) lines.push(r.dir);
  }
  // Líneas: si hay dos con signos opuestos, la evaluación no cuenta para esta unidad.
  const pos = lines.some((d) => d > 0), neg = lines.some((d) => d < 0);
  m[11] = pos && neg ? 0 : pos ? 1 : neg ? -1 : 0;
  return m;
};

/**
 * H3: espera hasta 20 velas un cierre más allá del disparador; entra a la apertura siguiente; sale al tocar el
 * objetivo, al tocar el disparador ∓ 1 ATR, o a las 20 velas de la entrada. Si una vela toca los dos, sale en contra.
 * Devuelve el retorno neto, o null si no se activó o si faltan velas para resolverlo.
 */
E.scenarioTrade = function (cs: C[], i: number, up: boolean, trigger: number, target: number, atrAbs: number): number | null {
  let j = -1;
  for (let k = i + 1; k <= i + E.HZ && k < cs.length; k++) if (up ? cs[k].close > trigger : cs[k].close < trigger) { j = k; break; }
  if (j < 0) return null;
  const e = j + 1, last = j + E.HZ;
  if (last >= cs.length) return null;
  const entry = cs[e].open;
  const stop = up ? trigger - atrAbs : trigger + atrAbs;
  let exit = cs[last].close;
  for (let k = e; k <= last; k++) {
    const hitStop = up ? cs[k].low <= stop : cs[k].high >= stop;
    const hitTarget = up ? cs[k].high >= target : cs[k].low <= target;
    if (hitStop) { exit = stop; break; }
    if (hitTarget) { exit = target; break; }
  }
  const gross = up ? exit / entry - 1 : 1 - exit / entry;
  return gross - E.COST;
};

/** Evalúa la vela i de una serie: ventana = las 500 velas cerradas que terminan en i. Nada posterior a i entra al análisis. */
E.evalAt = function (sym: string, tf: string, cs: C[], i: number, higher: Record<string, H[]>): Rec | null {
  if (i < E.W - 1 || i + E.HZ >= cs.length) return null;
  const win = cs.slice(i - E.W + 1, i + 1);
  const closeMs = (cs[i].time + E.TF_SEC[tf]) * 1000;
  const hi = E.HIGHER.map((h: string) => {
    const all = higher[h] || [];
    let n = all.length;                       // últimas 260 velas mayores ya cerradas al cierre de la vela evaluada
    while (n > 0 && all[n - 1].closeMs > closeMs) n--;
    return { timeframe: h, candles: all.slice(Math.max(0, n - 260), n) };
  });
  const a = analyzeMarket(win as any, `${sym}/USDT`, tf, hi);
  const r = cs[i + E.HZ].close / cs[i + 1].open - 1;
  const rec: Rec = {
    sym, tf, t: cs[i].time, day: Math.floor(closeMs / 86400000), r,
    m: E.motiveSigns(a.outlook.reasons, tf),
    lean: a.outlook.lean === "alcista" ? 1 : a.outlook.lean === "bajista" ? -1 : 0,
    h3: [], h4: [], h5: [],
  };
  const atrAbs = atr(win as any, 14);
  for (const sc of a.outlook.scenarios) {
    if (sc.key === "base" || sc.triggerPrice == null || sc.target == null || sc.trigger.includes("se mantiene")) continue;
    const net = E.scenarioTrade(cs, i, sc.key === "alcista", sc.triggerPrice, sc.target, atrAbs);
    if (net != null) rec.h3.push(net);
  }
  for (const tl of a.drawing.trendlines) {
    const sup = tl.role === "soporte";
    if (tl.state === "ruptura" || tl.state === "retesteo") rec.h4.push([tl.state === "retesteo" ? 1 : 0, sup ? -r : r]);
    else if (tl.state === "vigente") rec.h5.push([tl.touches.length, sup ? r : -r]);
  }
  return rec;
};

/** Recorre una serie evaluando cada STEP velas dentro del período de desarrollo. Reanudable (i0) y con presupuesto de tiempo. */
E.runSeries = function (sym: string, tf: string, cs: C[], higher: Record<string, H[]>, i0?: number, budgetMs?: number): { next: number; done: boolean } {
  const t0 = Date.now();
  let i = i0 ?? -1;
  if (i < 0) { i = E.W - 1; while (i < cs.length && cs[i].time * 1000 < E.DEV_FROM) i++; }
  for (; i + E.HZ < cs.length; i += E.STEP) {
    if ((cs[i + E.HZ].time + E.TF_SEC[tf]) * 1000 > E.DEV_END) break;
    const rec = E.evalAt(sym, tf, cs, i, higher);
    if (rec) E.recs.push(rec);
    if (budgetMs && Date.now() - t0 > budgetMs) return { next: i + E.STEP, done: false };
  }
  return { next: i, done: true };
};

E.run = async function () {
  E.recs = []; E.status.run = { done: 0, total: E.SYMS.length * 2, n: 0, ok: false, t0: Date.now() };
  for (const s of E.SYMS) {
    const h1: C[] = E.data[s];
    for (const tf of ["1h", "4h"]) {
      const cs = tf === "1h" ? h1 : E.agg4h(h1);
      let st = { next: -1, done: false } as { next: number; done: boolean };
      while (!st.done) {
        st = E.runSeries(s, tf, cs, E.higher[s] || {}, st.next, 3000);
        E.status.run.n = E.recs.length;
        await new Promise((z) => setTimeout(z, 0));
      }
      E.status.run.done++;
    }
  }
  E.status.run.ok = true; E.status.run.ms = Date.now() - E.status.run.t0;
};

// ---------------------------------------------------------------- estadística
function rng(seed: number) { let s = seed >>> 0; return () => { s = (s + 0x6D2B79F5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

/** Spearman con pesos enteros (multiplicidad de cada observación): rangos promedio con empates, después Pearson ponderado. */
E.spearmanW = function (x: number[], y: number[], w: number[], ordX: number[], ordY: number[]): number {
  const n = x.length;
  const rx = new Float64Array(n), ry = new Float64Array(n);
  const fill = (v: number[], ord: number[], out: Float64Array) => {
    let cum = 0, a = 0;
    while (a < n) {
      let b = a, c = w[ord[a]];
      while (b + 1 < n && v[ord[b + 1]] === v[ord[a]]) { b++; c += w[ord[b]]; }
      const rk = cum + (c + 1) / 2;
      for (let k = a; k <= b; k++) out[ord[k]] = rk;
      cum += c; a = b + 1;
    }
  };
  fill(x, ordX, rx); fill(y, ordY, ry);
  let sw = 0, mx = 0, my = 0;
  for (let i = 0; i < n; i++) { sw += w[i]; mx += w[i] * rx[i]; my += w[i] * ry[i]; }
  if (!sw) return 0;
  mx /= sw; my /= sw;
  let sxy = 0, sxx = 0, syy = 0;
  for (let i = 0; i < n; i++) { const dx = rx[i] - mx, dy = ry[i] - my; sxy += w[i] * dx * dy; sxx += w[i] * dx * dx; syy += w[i] * dy * dy; }
  return sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : 0;
};
const order = (v: number[]) => v.map((_, i) => i).sort((a, b) => v[a] - v[b]);

/**
 * Bootstrap en bloques de un día: se sortean días con reposición y cada observación pesa las veces que salió su día.
 * `stat(w)` calcula el estadístico con esos pesos. p unilateral = fracción de repeticiones con estadístico <= 0.
 */
E.bootP = function (days: number[], stat: (w: number[]) => number, seed = 24): number {
  const uniq = Array.from(new Set(days)); const D = uniq.length;
  if (D < 2) return 1;
  const pos = new Map<number, number>(); uniq.forEach((d, k) => pos.set(d, k));
  const di = days.map((d) => pos.get(d)!);
  const R = rng(seed); const cnt = new Int32Array(D); const w = new Array(days.length);
  let le = 0;
  for (let b = 0; b < E.REPS; b++) {
    cnt.fill(0);
    for (let k = 0; k < D; k++) cnt[Math.floor(R() * D)]++;
    for (let i = 0; i < di.length; i++) w[i] = cnt[di[i]];
    if (stat(w) <= 0) le++;
  }
  return (le + 1) / (E.REPS + 1);
};

const wmean = (v: number[], w: number[]) => { let s = 0, sw = 0; for (let i = 0; i < v.length; i++) { s += w[i] * v[i]; sw += w[i]; } return sw ? s / sw : 0; };
const ones = (n: number) => new Array(n).fill(1);
function pf(v: number[]) { let g = 0, l = 0; for (const x of v) { if (x > 0) g += x; else l -= x; } return l > 0 ? g / l : g > 0 ? 99 : 0; }

/** Las 16 pruebas del preregistro sobre un conjunto de evaluaciones. */
E.tests = function (recs: Rec[]) {
  const rows: any[] = [];
  // H1: 12 motivos. IC de Spearman entre el signo y el retorno de referencia (neutros fuera).
  for (let k = 0; k < 12; k++) {
    const sel = recs.filter((r) => r.m[k] !== 0);
    const x = sel.map((r) => r.m[k]), y = sel.map((r) => r.r), d = sel.map((r) => r.day);
    const row: any = { id: `H1.${k + 1}`, name: E.MOTIVES[k], kind: "ic", n: sel.length };
    if (sel.length >= E.MIN_N) {
      const ox = order(x), oy = order(y);
      row.stat = E.spearmanW(x, y, ones(sel.length), ox, oy);
      row.p = E.bootP(d, (w: number[]) => E.spearmanW(x, y, w, ox, oy), 100 + k);
      const tr = sel.map((r) => r.m[k] * r.r - E.COST);
      row.ev = wmean(tr, ones(tr.length)) * 100; row.pf = pf(tr);
      row.hit = 100 * sel.filter((r) => r.m[k] * r.r > 0).length / sel.length;
      row.up = x.filter((v) => v > 0).length;
    }
    rows.push(row);
  }
  // H2: lado de la lectura completa. EV neto por operación.
  {
    const sel = recs.filter((r) => r.lean !== 0);
    const tr = sel.map((r) => r.lean * r.r - E.COST), d = sel.map((r) => r.day);
    const row: any = { id: "H2", name: "lectura completa (lean)", kind: "ev", n: sel.length };
    if (sel.length >= E.MIN_N) {
      row.stat = wmean(tr, ones(tr.length)) * 100; row.ev = row.stat; row.pf = pf(tr);
      row.hit = 100 * tr.filter((v) => v > 0).length / tr.length;
      row.p = E.bootP(d, (w: number[]) => wmean(tr, w), 200);
      row.up = sel.filter((r) => r.lean > 0).length;
    }
    rows.push(row);
  }
  // H3: escenarios activados (alcista y bajista juntos). EV neto por operación.
  {
    const tr: number[] = [], d: number[] = [];
    for (const r of recs) for (const v of r.h3) { tr.push(v); d.push(r.day); }
    const row: any = { id: "H3", name: "escenario activado hasta objetivo", kind: "ev", n: tr.length };
    if (tr.length >= E.MIN_N) {
      row.stat = wmean(tr, ones(tr.length)) * 100; row.ev = row.stat; row.pf = pf(tr);
      row.hit = 100 * tr.filter((v) => v > 0).length / tr.length;
      row.p = E.bootP(d, (w: number[]) => wmean(tr, w), 300);
    }
    rows.push(row);
  }
  // H4: retesteo menos ruptura sola, en retorno firmado por el sentido de la ruptura.
  {
    const g: number[] = [], v: number[] = [], d: number[] = [];
    for (const r of recs) for (const [grp, sr] of r.h4) { g.push(grp); v.push(sr); d.push(r.day); }
    const n1 = g.filter((x) => x === 1).length, n0 = g.length - n1;
    const diff = (w: number[]) => {
      let s1 = 0, w1 = 0, s0 = 0, w0 = 0;
      for (let i = 0; i < g.length; i++) { if (g[i] === 1) { s1 += w[i] * v[i]; w1 += w[i]; } else { s0 += w[i] * v[i]; w0 += w[i]; } }
      return w1 && w0 ? s1 / w1 - s0 / w0 : 0;
    };
    const row: any = { id: "H4", name: "retesteo vs ruptura sola", kind: "diff", n: g.length, nRetest: n1, nBreak: n0 };
    if (n1 >= E.MIN_N && n0 >= E.MIN_N) {
      row.stat = diff(ones(g.length)) * 100;
      row.mRetest = 100 * wmean(v.filter((_, i) => g[i] === 1), ones(n1)); row.mBreak = 100 * wmean(v.filter((_, i) => g[i] === 0), ones(n0));
      row.p = E.bootP(d, diff, 400);
    }
    rows.push(row);
  }
  // H5: cantidad de toques contra el retorno a favor de la línea vigente.
  {
    const x: number[] = [], y: number[] = [], d: number[] = [];
    for (const r of recs) for (const [t, sr] of r.h5) { x.push(t); y.push(sr); d.push(r.day); }
    const row: any = { id: "H5", name: "más toques, línea más fuerte", kind: "ic", n: x.length };
    if (x.length >= E.MIN_N) {
      const ox = order(x), oy = order(y);
      row.stat = E.spearmanW(x, y, ones(x.length), ox, oy);
      row.p = E.bootP(d, (w: number[]) => E.spearmanW(x, y, w, ox, oy), 500);
      row.mean = 100 * wmean(y, ones(y.length));
      const byT: Record<string, number[]> = {};
      for (let i = 0; i < x.length; i++) (byT[x[i] >= 4 ? "4+" : String(x[i])] ||= []).push(y[i]);
      row.byTouches = Object.fromEntries(Object.entries(byT).map(([k, a]) => [k, { n: a.length, m: +(100 * wmean(a, ones(a.length))).toFixed(3) }]));
    }
    rows.push(row);
  }
  // Benjamini-Hochberg sobre las 16 pruebas; las de muestra insuficiente no pasan.
  const m = rows.length;
  const withP = rows.filter((r) => r.p != null).sort((a, b) => a.p - b.p);
  let kMax = 0;
  withP.forEach((r, idx) => { if (r.p <= (E.Q * (idx + 1)) / m) kMax = idx + 1; });
  withP.forEach((r, idx) => { r.bh = idx < kMax && r.stat > 0 && (r.kind !== "ev" || r.pf > 1); });
  for (const r of rows) if (r.p == null) { r.bh = false; r.insuf = true; }
  return { m, rows, bhThreshold: kMax ? (E.Q * kMax) / m : E.Q / m };
};

E.summary = function () {
  const s = E.tests(E.recs);
  const by = (f: (r: Rec) => string) => { const o: Record<string, number> = {}; for (const r of E.recs) o[f(r)] = (o[f(r)] || 0) + 1; return o; };
  E._sum = { ...s, n: E.recs.length, byTf: by((r) => r.tf), bySym: by((r) => r.sym), leans: by((r) => String(r.lean)),
    period: [new Date(E.DEV_FROM).toISOString().slice(0, 10), new Date(E.DEV_END).toISOString().slice(0, 10)], holdoutAccess: E.holdoutAccess, ranAt: new Date().toISOString() };
  return E._sum;
};

(globalThis as any).E24 = E;
export default E;

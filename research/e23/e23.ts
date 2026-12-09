// E23 — ¿Tienen borde los patrones y el análisis que dibuja el portal?
// Preregistro: engine/docs/prereg-e23-patrones-y-analizar-20261209.md
// Usa EXACTAMENTE los detectores del portal (portal/lib). Corre en navegador (Binance público) o en node (datos inyectados).
import { detectChartPatterns } from "./frozen/chartPatterns";
import { detectCandlePatterns } from "./frozen/candlePatterns";
import { analyzeMarket } from "./frozen/analyzer";
import { computeProjection } from "./frozen/projection";

type C = { time: number; open: number; high: number; low: number; close: number; volume: number };
type Trade = { u: string; tf: string; sym: string; t: number; r: number; fresh?: boolean; x?: string };

const E: any = {};
E.SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK", "AVAX", "LTC"];
E.START = Date.UTC(2021, 0, 1);
E.END = Date.UTC(2026, 11, 8);
E.DEV_FROM = Date.UTC(2021, 2, 1);
E.DEV_END = Date.UTC(2024, 6, 1);
E.COST = 0.0025;
E.W = 500; E.HP = 48; E.HF = 12; E.HPROJ = 20; E.MIN_N = 100;
E.STEP = { "1h": 1, "4h": 1 };
E.data = {}; E.trades = [] as Trade[]; E.misc = {}; E.status = {}; E.holdoutAccess = [];

E.fetchSeries = async function (sym: string): Promise<C[]> {
  const out: C[] = []; let s = E.START;
  while (s < E.END) {
    let r: any, tries = 0;
    while (true) {
      try { r = await fetch(`${E.BASE || ""}/api/v3/klines?symbol=${sym}USDT&interval=1h&startTime=${s}&endTime=${E.END - 1}&limit=1000`); if (r.status === 200) break; } catch (e) {}
      if (++tries > 6) throw new Error("fetch fail " + sym);
      await new Promise((z) => setTimeout(z, 2000 * tries));
    }
    const k = await r.json(); if (!k.length) break;
    for (const x of k) { if (x[6] >= E.END) continue; out.push({ time: x[0] / 1000, open: +x[1], high: +x[2], low: +x[3], close: +x[4], volume: +x[5] }); }
    s = k[k.length - 1][0] + 3600e3;
  }
  return out;
};
E.download = async function () {
  E.status = { dl: 0, err: [] };
  for (const s of E.SYMS) { try { E.data[s] = await E.fetchSeries(s); } catch (e) { E.status.err.push(String(e)); } E.status.dl++; }
  E.status.dlOk = true;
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

function keyOf(p: any): string {
  const ts: number[] = [];
  for (const l of p.lines) for (const pt of l.points) ts.push(+pt.time);
  return `${p.nameEn}|${p.bias}|${ts.length ? Math.min(...ts) : 0}|${ts.length ? Math.max(...ts) : p.description}`;
}

// Recorre una serie; tFrom/tTo (ms) acotan las ENTRADAS. Nunca usa velas > t para decidir.
E.runSeries = function (sym: string, tf: string, cs: C[], tFrom: number, tTo: number, i0?: number, budgetMs?: number, st?: any) {
  st = st || { seen: new Set<string>(), prevConf: new Set<string>(), prevAct: "", i: Math.max(E.W - 1, 0) };
  const n = cs.length, tStart = Date.now(), step = E.STEP[tf] || 1;
  let i = i0 ?? st.i;
  for (; i < n - 1; i += step) {
    if (budgetMs && Date.now() - tStart > budgetMs) break;
    const tEntry = cs[i + 1].time * 1000;
    if (tEntry >= tTo) { i = n; break; }
    const win = cs.slice(i - E.W + 1, i + 1);
    const inRange = tEntry >= tFrom;
    const P = cs[i + 1].open;
    // A. patrones chartistas
    const pats = detectChartPatterns(win as any);
    const conf = new Set<string>();
    for (const p of pats) {
      if (p.status !== "confirmed") continue;
      const k = keyOf(p); conf.add(k);
      if (st.prevConf.has(k) || st.seen.has(k)) continue;
      st.seen.add(k);
      if (!inRange || st.warm !== true) continue;
      const u = `P:${p.nameEn}:${p.bias}`;
      const long = p.bias === "bullish";
      const ok = p.stop != null && p.target != null && (long ? p.stop < P && P < p.target : p.target < P && P < p.stop);
      if (!ok) { E.misc[u + ":noop"] = (E.misc[u + ":noop"] || 0) + 1; continue; }
      let exit = NaN, x = "time";
      const jmax = Math.min(i + E.HP, n - 1);
      if (jmax < i + E.HP) continue; // sin horizonte completo
      for (let j = i + 1; j <= jmax; j++) {
        const hitStop = long ? cs[j].low <= p.stop! : cs[j].high >= p.stop!;
        const hitTgt = long ? cs[j].high >= p.target! : cs[j].low <= p.target!;
        if (hitStop) { exit = p.stop!; x = "stop"; break; }
        if (hitTgt) { exit = p.target!; x = "target"; break; }
      }
      if (isNaN(exit)) exit = cs[jmax].close;
      const g = long ? exit / P - 1 : 1 - exit / P;
      let lastPivot = 0; for (const l of p.lines) for (const pt of l.points) lastPivot = Math.max(lastPivot, +pt.time);
      const barSec = cs[1].time - cs[0].time;
      E.trades.push({ u, tf, sym, t: tEntry, r: g - E.COST, fresh: (cs[i].time - lastPivot) / barSec <= 30, x });
    }
    st.prevConf = conf;
    if (i + E.HPROJ < n && inRange && st.warm === true) {
      // B. velas
      for (const cp of detectCandlePatterns(win as any, 15)) {
        if (cp.strength < 2 || cp.idx !== win.length - 1) continue;
        const g = cs[i + E.HF].close / P - 1;
        E.trades.push({ u: `V:${cp.nameEn}:${cp.bias}`, tf, sym, t: tEntry, r: (cp.bias === "bullish" ? g : -g) - E.COST });
      }
    }
    // C. Analizar
    const a = analyzeMarket(win as any, sym, tf);
    if (i + E.HPROJ < n && inRange && st.warm === true) {
      const g = cs[i + E.HF].close / P - 1;
      if ((a.action === "BUY" || a.action === "SELL") && a.action !== st.prevAct) {
        E.trades.push({ u: `A:${a.action}`, tf, sym, t: tEntry, r: (a.action === "BUY" ? g : -g) - E.COST });
      }
      if (a.bias !== "neutral" && i % 6 === 0) {
        (E.misc.cs = E.misc.cs || []).push([tEntry, a.contextScore.total, a.bias === "bullish" ? g : -g]);
      }
      // D. Proyección
      if (i % 5 === 0) {
        const pr = computeProjection(win as any, E.HPROJ, 60);
        if (pr) {
          const end = cs[i + E.HPROJ].close;
          (E.misc.cov = E.misc.cov || []).push([tEntry, end >= pr.endLower && end <= pr.endUpper ? 1 : 0]);
          if (pr.direction !== "flat") {
            const g2 = end / P - 1;
            E.trades.push({ u: `R:${pr.direction}`, tf, sym, t: tEntry, r: (pr.direction === "up" ? g2 : -g2) - E.COST });
          }
        }
      }
    }
    st.prevAct = a.action;
    st.warm = true;
  }
  st.i = i; st.done = i >= n - 1;
  return st;
};

// Corre todo en trozos (no bloquea la pestaña). part: "dev" | "holdout"
E.run = async function (part: string) {
  const tFrom = part === "dev" ? E.DEV_FROM : E.DEV_END, tTo = part === "dev" ? E.DEV_END : E.END;
  if (part === "holdout") E.holdoutAccess.push(new Date().toISOString());
  E.trades = []; E.misc = {}; E.status.run = { part, done: 0, total: E.SYMS.length * 2, ok: false, t0: Date.now() };
  for (const sym of E.SYMS) {
    const h1: C[] = E.data[sym]; if (!h1) continue;
    for (const tf of ["1h", "4h"]) {
      const cs = tf === "1h" ? h1 : E.agg4h(h1);
      // arranca W velas antes de tFrom para calentar el estado (sin registrar)
      let i0 = E.W - 1; while (i0 < cs.length && cs[i0].time * 1000 < tFrom - 0) i0++;
      i0 = Math.max(E.W - 1, i0 - 50);
      let st: any = undefined, first = true;
      do { st = E.runSeries(sym, tf, cs, tFrom, tTo, first ? i0 : undefined, 200, st); first = false; E.status.run.at = `${sym} ${tf} ${st.i}/${cs.length}`; await new Promise((z) => setTimeout(z, 0)); } while (!st.done);
      E.status.run.done++;
    }
  }
  E.status.run.ok = true; E.status.run.ms = Date.now() - E.status.run.t0;
};

function rng(seed: number) { let s = seed >>> 0; return () => { s = (s + 0x6D2B79F5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
// p unilateral H0: media <= 0, bootstrap por día UTC (bloques), 2000 réplicas
E.pBoot = function (ts: number[], rs: number[], seed = 23) {
  const days = new Map<number, [number, number]>();
  for (let i = 0; i < ts.length; i++) { const d = Math.floor(ts[i] / 864e5); const v = days.get(d) || [0, 0]; v[0] += rs[i]; v[1]++; days.set(d, v); }
  const arr = [...days.values()], m = arr.length, R = rng(seed); let le = 0;
  for (let b = 0; b < 2000; b++) { let s = 0, c = 0; for (let k = 0; k < m; k++) { const v = arr[(R() * m) | 0]; s += v[0]; c += v[1]; } if (c > 0 && s / c <= 0) le++; }
  return (le + 1) / 2001;
};
function wilson(k: number, n: number) { if (!n) return [0, 0]; const z = 1.96, p = k / n, d = 1 + z * z / n, c = p + z * z / (2 * n), h = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)); return [(c - h) / d, (c + h) / d]; }
E.stat = function (tr: Trade[]) {
  const n = tr.length; if (!n) return { n: 0 };
  let w = 0, gs = 0, ls = 0, s = 0;
  for (const t of tr) { s += t.r; if (t.r > 0) { w++; gs += t.r; } else ls -= t.r; }
  const ci = wilson(w, n);
  return { n, hit: w / n, lo: ci[0], hi: ci[1], avgW: w ? gs / w : 0, avgL: n - w ? -ls / (n - w) : 0, ev: s / n, pf: ls > 0 ? gs / ls : Infinity, p: E.pBoot(tr.map((t) => t.t), tr.map((t) => t.r)) };
};
E.summary = function () {
  const by = new Map<string, Trade[]>();
  for (const t of E.trades) { if (!by.has(t.u)) by.set(t.u, []); by.get(t.u)!.push(t); }
  const rows: any[] = [];
  for (const [u, tr] of by) {
    const s: any = E.stat(tr); s.u = u; s.noop = E.misc[u + ":noop"] || 0;
    s.h1 = E.stat(tr.filter((t) => t.tf === "1h")); s.h4 = E.stat(tr.filter((t) => t.tf === "4h"));
    if (u[0] === "P") { s.fresh = E.stat(tr.filter((t) => t.fresh)); const x: any = {}; for (const t of tr) x[t.x!] = (x[t.x!] || 0) + 1; s.x = x; }
    rows.push(s);
  }
  // BH q=0.05 sobre elegibles
  const el = rows.filter((r) => r.n >= E.MIN_N).sort((a, b) => a.p - b.p); const m = el.length; let kmax = -1;
  el.forEach((r, i) => { if (r.p <= 0.05 * (i + 1) / m) kmax = i; });
  el.forEach((r, i) => { r.bh = i <= kmax && r.ev > 0 && r.pf > 1; });
  rows.sort((a, b) => (a.u < b.u ? -1 : 1));
  const out: any = { rows, nTests: m, passed: el.filter((r) => r.bh).map((r) => r.u) };
  if (E.misc.cov) { const c = E.misc.cov; const k = c.reduce((s: number, v: number[]) => s + v[1], 0); out.cov = { n: c.length, cov: k / c.length, ci: wilson(k, c.length) }; }
  if (E.misc.cs) out.cs = E.icCS(E.misc.cs);
  return out;
};
function rank(a: number[]) { const idx = a.map((v, i) => [v, i]).sort((x, y) => x[0] - y[0]); const r = new Array(a.length); let i = 0; while (i < idx.length) { let j = i; while (j + 1 < idx.length && idx[j + 1][0] === idx[i][0]) j++; for (let k = i; k <= j; k++) r[idx[k][1]] = (i + j) / 2; i = j + 1; } return r; }
function corr(x: number[], y: number[]) { const n = x.length; let mx = 0, my = 0; for (let i = 0; i < n; i++) { mx += x[i]; my += y[i]; } mx /= n; my /= n; let a = 0, b = 0, c = 0; for (let i = 0; i < n; i++) { a += (x[i] - mx) * (y[i] - my); b += (x[i] - mx) ** 2; c += (y[i] - my) ** 2; } return b && c ? a / Math.sqrt(b * c) : 0; }
E.icCS = function (rows: number[][]) {
  const ic = corr(rank(rows.map((r) => r[1])), rank(rows.map((r) => r[2])));
  // p unilateral (IC <= 0) por bootstrap de semanas
  const wk = new Map<number, number[][]>(); for (const r of rows) { const w = Math.floor(r[0] / 6048e5); if (!wk.has(w)) wk.set(w, []); wk.get(w)!.push(r); }
  const arr = [...wk.values()], R = rng(7); let le = 0; const B = 300;
  for (let b = 0; b < B; b++) { const s: number[][] = []; for (let k = 0; k < arr.length; k++) for (const r of arr[(R() * arr.length) | 0]) s.push(r); if (corr(rank(s.map((r) => r[1])), rank(s.map((r) => r[2]))) <= 0) le++; }
  const bucket = (lo: number, hi: number) => { const s = rows.filter((r) => r[1] >= lo && r[1] < hi); return { n: s.length, ev: s.length ? s.reduce((a, r) => a + r[2], 0) / s.length - E.COST : 0 }; };
  return { n: rows.length, ic, p: (le + 1) / (B + 1), b: { "<40": bucket(0, 40), "40-60": bucket(40, 60), "60-75": bucket(60, 75), ">=75": bucket(75, 101) } };
};
// Extensión descriptiva posterior al preregistro (NO está en el bundle que corrió; se ejecutó este mismo cálculo
// a mano en el navegador sobre los datos ya bajados): cobertura de la banda PLANA (centrada en el último cierre,
// ±σ·√20, σ = desvío muestral de los 59 retornos log de las últimas 60 velas), mismo muestreo que la sección D.
E.flatCoverage = function (part = "dev") {
  const tFrom = part === "dev" ? E.DEV_FROM : E.DEV_END, tTo = part === "dev" ? E.DEV_END : E.END;
  if (part !== "dev") E.holdoutAccess.push(new Date().toISOString());
  let k = 0, n = 0;
  for (const sym of E.SYMS) for (const tf of ["1h", "4h"]) {
    const h1: C[] = E.data[sym]; if (!h1) continue;
    const cs = tf === "1h" ? h1 : E.agg4h(h1);
    for (let i = E.W; i < cs.length - 21; i++) {
      if (i % 5 !== 0) continue;
      const te = cs[i + 1].time * 1000; if (te < tFrom || te >= tTo) continue;
      const y: number[] = []; for (let j = i - 59; j <= i; j++) y.push(Math.log(cs[j].close));
      const r: number[] = []; for (let j = 1; j < 60; j++) r.push(y[j] - y[j - 1]);
      const m = r.reduce((a, b) => a + b, 0) / r.length;
      const sg = Math.sqrt(r.reduce((a, b) => a + (b - m) ** 2, 0) / (r.length - 1));
      const band = sg * Math.sqrt(E.HPROJ), c = cs[i].close, end = cs[i + E.HPROJ].close;
      n++; if (end >= c * Math.exp(-band) && end <= c * Math.exp(band)) k++;
    }
  }
  return { n, k, cov: n ? k / n : 0 };
};
const f = (x: number, d = 2) => (x * 100).toFixed(d);
E.line = function (r: any) { return r.n ? `${r.u || ""} n${r.n} hit${f(r.hit, 1)}(${f(r.lo, 0)}-${f(r.hi, 0)}) W${f(r.avgW)} L${f(r.avgL)} EV${f(r.ev, 3)} PF${r.pf.toFixed(2)} p${r.p.toFixed(3)}${r.bh ? " BH" : ""}` : "n0"; };
E.report = function (a = 0, b = 99) { const s = E._sum || (E._sum = E.summary()); return s.rows.slice(a, b).map(E.line).join("\n"); };

(globalThis as any).E23 = E;
export default E;

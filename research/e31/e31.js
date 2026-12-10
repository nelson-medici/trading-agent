// E31 Parte A · capturador de eventos · se corre en una pestaña de https://data.binance.vision (misma-origen).
// Preregistro: engine/docs/prereg-e31-capturador-eventos-20261210.md (commit 51ab980). Solo datos públicos.
// Uso: pegar en la consola; E31.loadAll() en segundo plano; E31.progress; E31.stats('dev'); holdout: E31.stats('holdout', [ids]).
(() => {
const COINS = ['BTC','ETH','SOL','XRP','DOGE','BNB','ADA','LINK','AVAX','LTC','DOT','TRX','ATOM','NEAR','FIL','APT','ARB','OP','INJ','1000PEPE'];
const M5 = 300000, T0 = Date.UTC(2022, 5, 1), TEND = Date.UTC(2026, 11, 9);
const DEV_START = Date.UTC(2022, 6, 1), HO_START = Date.UTC(2025, 6, 1), HALF = Date.UTC(2024, 0, 1);
const N = (TEND - T0) / M5, W = 8640, MINW = Math.floor(W * 0.8), COOL = 48, COST = 0.0014;
const HS = { '1h': 12, '4h': 48, '24h': 288 };
const FAM = ['F1','F2','F3','F4','F5a','F5b','F6a','F6b','F7a','F7b'];
const FADE = { F1: 1, F2: -1, F3: -1, F4: 1, F5a: -1, F5b: 1, F6a: -1, F6b: 1, F7a: -1, F7b: 1 }; // +1 largo, −1 corto
const E = window.E31 = { progress: {}, trades: [], errors: [] };

async function unz(url) {
  const r = await fetch(url); if (r.status !== 200) return null;
  const buf = new Uint8Array(await r.arrayBuffer()); const dv = new DataView(buf.buffer);
  const cs = dv.getUint32(18, true), nl = dv.getUint16(26, true), el = dv.getUint16(28, true), s = 30 + nl + el;
  const st = new Blob([buf.slice(s, s + cs)]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
  return await new Response(st).text();
}
async function pool(items, k, fn) { let i = 0; await Promise.all(Array.from({ length: k }, async () => { while (i < items.length) { const j = i++; try { await fn(items[j]); } catch (e) { E.errors.push(String(e).slice(0, 80)); } } })); }
const months = []; for (let k = 0; ; k++) { const y = 2022 + Math.floor((5 + k) / 12), m = (5 + k) % 12; if (Date.UTC(y, m) >= TEND) break; months.push([y, m]); }
const ym = ([y, m]) => `${y}-${String(m + 1).padStart(2, '0')}`;
const days = []; for (let t = T0; t < TEND; t += 86400000) days.push(new Date(t).toISOString().slice(0, 10));

async function loadCoin(c) {
  const S = c + 'USDT', P = E.progress[c] = { k: 0, m: 0, f: 0 };
  const o = new Float32Array(N).fill(NaN), h = new Float32Array(N).fill(NaN), l = new Float32Array(N).fill(NaN), cl = new Float32Array(N).fill(NaN);
  const buy = new Float32Array(N).fill(NaN), vol = new Float32Array(N).fill(NaN), oi = new Float64Array(N).fill(NaN), rat = new Float64Array(N).fill(NaN);
  const putK = (txt) => { for (const ln of txt.split('\n')) { const a = ln.split(','); const t = +a[0]; if (!(t >= T0)) continue; const i = (t - T0) / M5; if (i < 0 || i >= N || i % 1) continue; o[i] = +a[1]; h[i] = +a[2]; l[i] = +a[3]; cl[i] = +a[4]; vol[i] = +a[5]; buy[i] = +a[9]; } };
  await pool(months, 6, async (mm) => { const t = await unz(`/data/futures/um/monthly/klines/${S}/5m/${S}-5m-${ym(mm)}.zip`); if (t) putK(t); else if (mm[0] === 2026 && mm[1] === 11) { await pool(days.filter(d => d >= '2026-12-01'), 4, async d => { const u = await unz(`/data/futures/um/daily/klines/${S}/5m/${S}-5m-${d}.zip`); if (u) putK(u); }); } P.k++; });
  await pool(days, 24, async (d) => { const t = await unz(`/data/futures/um/daily/metrics/${S}/${S}-metrics-${d}.zip`); P.m++; if (!t) return;
    for (const ln of t.split('\n')) { const a = ln.split(','); if (a.length < 8 || a[0][0] !== '2') continue; const ct = Date.parse(a[0].replace(' ', 'T') + 'Z'); const i = (ct - M5 - T0) / M5; if (i < 0 || i >= N || i % 1) continue;
      const v = parseFloat(a[2]); if (v > 0) oi[i] = Math.log(v); const r = parseFloat(String(a[4]).replace(/"/g, '')); if (r > 0) rat[i] = Math.log(r); } });
  const fund = []; await pool(months, 6, async (mm) => { const t = await unz(`/data/futures/um/monthly/fundingRate/${S}/${S}-fundingRate-${ym(mm)}.zip`); P.f++; if (!t) return;
    for (const ln of t.split('\n')) { const a = ln.split(','); const ts = +a[0]; if (ts > 0) fund.push([Math.round(ts / 60000) * 60000, +a[2]]); } });
  fund.sort((x, y) => x[0] - y[0]);
  detect(c, { o, h, l, cl, buy, vol, oi, rat, fund }); P.done = true;
}

function zser(x) { // z de x[i] contra la ventana [i−W, i−1]; NaN si faltan datos
  const n = x.length, z = new Float32Array(n).fill(NaN); let s = 0, s2 = 0, k = 0;
  for (let i = 0; i < n; i++) {
    if (i - W - 1 >= 0) { const v = x[i - W - 1]; if (v === v) { s -= v; s2 -= v * v; k--; } }
    if (k >= MINW && x[i] === x[i]) { const m = s / k, sd = Math.sqrt(Math.max(s2 / k - m * m, 0)); if (sd > 0) z[i] = (x[i] - m) / sd; }
    const v = x[i]; if (v === v) { s += v; s2 += v * v; k++; } // se suma DESPUÉS de evaluar i: la ventana excluye la vela actual
  }
  return z;
}

function detect(c, D) {
  const { o, cl, buy, vol, oi, rat, fund } = D;
  const d15 = new Float64Array(N).fill(NaN), d60 = new Float64Array(N).fill(NaN), fl = new Float64Array(N).fill(NaN);
  for (let i = 12; i < N; i++) { d15[i] = oi[i] - oi[i - 3]; d60[i] = oi[i] - oi[i - 12];
    let b = 0, s = 0; for (let j = i - 2; j <= i; j++) { b += buy[j]; s += vol[j] - buy[j]; } if (b > 0 && s > 0) fl[i] = Math.log(b / s); }
  const z15 = zser(d15), z60 = zser(d60), zf = zser(fl), zr = zser(rat);
  const r = (i, k) => Math.log(cl[i] / cl[i - k]);
  const last = {}; FAM.forEach(f => last[f] = -1e9);
  const fundLong = (t0, t1) => { let s = 0; for (const [ts, v] of fund) { if (ts > t1) break; if (ts > t0) s += v; } return s; };
  const emit = (f, i, val) => {
    if (!f || i - last[f] < COOL) return; const e = i + 2; if (!(o[e] > 0)) return; last[f] = i;
    const t = T0 + i * M5, te = T0 + e * M5, row = { c, f, t, val };
    for (const [hk, hb] of Object.entries(HS)) { const x = e + hb - 1; if (x >= N || !(cl[x] > 0)) { row[hk] = null; continue; } row[hk] = [cl[x] / o[e] - 1, fundLong(te, T0 + (x + 1) * M5)]; }
    row.r24 = i >= 288 && cl[i - 288] > 0 ? r(i, 288) : null; row.r15 = r(i, 3);
    E.trades.push(row);
  };
  // al minimizar look-ahead: z15/z60 usan OI con create_time = cierre de la vela i
  for (let i = W; i < N; i++) {
    if (!(cl[i] > 0 && cl[i - 12] > 0)) continue;
    if (z15[i] <= -4) emit(r(i, 3) < 0 ? 'F1' : r(i, 3) > 0 ? 'F2' : null, i, z15[i]);
    if (z60[i] >= 4) { const x = r(i, 12); if (x > 0) emit('F3', i, z60[i]); else if (x < 0) emit('F4', i, z60[i]); }
    if (zf[i] >= 4) emit('F6a', i, zf[i]); if (zf[i] <= -4) emit('F6b', i, zf[i]);
    if (zr[i] >= 3) emit('F7a', i, zr[i]); if (zr[i] <= -3) emit('F7b', i, zr[i]);
  }
  for (const [ts, v] of fund) { const i = (ts - M5 - T0) / M5; if (i < W || i % 1 || i >= N) continue; if (v >= 0.0005) emit('F5a', i, v); else if (v <= -0.0003) emit('F5b', i, v); }
}

E.loadAll = async (coins = COINS) => { for (const c of coins) { try { await loadCoin(c); } catch (e) { E.errors.push(c + ': ' + e); } } E.loaded = true; };

function tstat(xs) { const n = xs.length; if (n < 3) return { n, mean: NaN, p: 1 }; const m = xs.reduce((a, b) => a + b, 0) / n; const sd = Math.sqrt(xs.reduce((a, b) => a + (b - m) ** 2, 0) / (n - 1)); const t = m / (sd / Math.sqrt(n));
  const p = 0.5 * erfc(t / Math.SQRT2); return { n, mean: m, t, p }; }
function erfc(x) { const z = Math.abs(x), t = 1 / (1 + 0.5 * z); const r = t * Math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 + t * (-0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277))))))))); return x >= 0 ? r : 2 - r; }

E.stats = (mode = 'dev', only = null) => {
  if (mode === 'holdout') { if (!only || !only.length) throw 'holdout solo con lista de pruebas'; E.holdoutAccess = (E.holdoutAccess || []).concat(new Date().toISOString()); }
  const inP = mode === 'dev' ? (t => t >= DEV_START && t < HO_START) : (t => t >= HO_START);
  const out = [];
  for (const f of FAM) for (const v of ['fade', 'follow']) for (const hk of Object.keys(HS)) {
    const id = `${f}-${v}-${hk}`; if (only && !only.includes(id)) continue;
    const sd = (v === 'fade' ? 1 : -1) * FADE[f];
    const tr = E.trades.filter(x => x.f === f && inP(x.t) && x[hk]).map(x => ({ c: x.c, t: x.t, net: sd * x[hk][0] - COST - sd * x[hk][1] }));
    if (!tr.length) { out.push({ id, n: 0 }); continue; }
    const byDay = {}; tr.forEach(x => { const d = Math.floor(x.t / 864e5); (byDay[d] = byDay[d] || []).push(x.net); });
    const dm = Object.values(byDay).map(a => a.reduce((p, q) => p + q, 0) / a.length); const ts = tstat(dm);
    const w = tr.filter(x => x.net > 0), lo = tr.filter(x => x.net <= 0); const gw = w.reduce((a, x) => a + x.net, 0), gl = -lo.reduce((a, x) => a + x.net, 0);
    const byC = {}; tr.forEach(x => { (byC[x.c] = byC[x.c] || []).push(x.net); }); const cs = Object.values(byC).filter(a => a.length >= 5); const cpos = cs.filter(a => a.reduce((p, q) => p + q, 0) > 0).length / (cs.length || 1);
    const h1 = tr.filter(x => x.t < HALF), h2 = tr.filter(x => x.t >= HALF); const mean = a => a.length ? a.reduce((p, x) => p + x.net, 0) / a.length : NaN;
    out.push({ id, n: tr.length, days: dm.length, wr: +(w.length / tr.length).toFixed(3), ev: +(100 * mean(tr)).toFixed(3), pf: +(gl > 0 ? gw / gl : 99).toFixed(2), p: +ts.p.toFixed(5), cpos: +cpos.toFixed(2), hA: +(100 * mean(h1)).toFixed(3), hB: +(100 * mean(h2)).toFixed(3), worstDay: +(100 * Math.min(...dm)).toFixed(2), perDay: +(tr.length / ((mode === 'dev' ? HO_START - DEV_START : TEND - HO_START) / 864e5)).toFixed(2) });
  }
  const valid = out.filter(x => x.n > 0).sort((a, b) => a.p - b.p); const m = out.length;
  valid.forEach((x, k) => { x.bhThr = +(0.05 * (k + 1) / m).toFixed(5); });
  let kmax = -1; valid.forEach((x, k) => { if (x.p <= x.bhThr) kmax = k; }); valid.forEach((x, k) => { x.bh = k <= kmax; });
  valid.forEach(x => { x.pass = mode === 'dev' ? (x.bh && x.n >= 100 && x.ev > 0 && x.pf > 1.1 && x.cpos >= 0.6 && x.hA > 0 && x.hB > 0) : (x.p <= 0.05 / m && x.pf > 1 && x.ev > 0); });
  E.last = out; return out;
};
})();

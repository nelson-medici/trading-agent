// E32 · cortos tras subida brusca en régimen bajista · corre en una pestaña de https://data.binance.vision (Chrome de Nelson).
// Preregistro: knowledge/claude/prereg-e32-cortos-subida-regimen-bajista-20261210.md (sha256 d546dfc3…).
(() => {
const COINS = ['BTC','ETH','SOL','XRP','DOGE','BNB','ADA','LINK','AVAX','LTC','DOT','TRX','ATOM','NEAR','FIL','UNI','AAVE','BCH','ETC','XLM'];
const M5 = 300000, D = 86400000, T0 = Date.UTC(2022, 5, 1), TEND = Date.UTC(2026, 11, 10);
const DEV0 = Date.UTC(2023, 0, 1), HALF = Date.UTC(2024, 3, 1), HO0 = Date.UTC(2025, 6, 1), COST = 0.00095;
const N = (TEND - T0) / M5;
const E = window.E32 = { progress: {}, data: {}, errors: [] };
async function unz(url) {
  const r = await fetch(url); if (r.status !== 200) return null;
  const buf = new Uint8Array(await r.arrayBuffer()); const dv = new DataView(buf.buffer);
  const cs = dv.getUint32(18, true), nl = dv.getUint16(26, true), el = dv.getUint16(28, true), s = 30 + nl + el;
  const st = new Blob([buf.slice(s, s + cs)]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
  return await new Response(st).text();
}
async function pool(items, k, fn) { let i = 0; await Promise.all(Array.from({ length: k }, async () => { while (i < items.length) { const j = i++; try { await fn(items[j]); } catch (e) { E.errors.push(String(e).slice(0, 80)); } } })); }
const months = []; for (let k = 0; ; k++) { const y = 2022 + Math.floor((5 + k) / 12), m = (5 + k) % 12; if (Date.UTC(y, m) >= Date.UTC(2026, 11)) break; months.push([y, m]); }
const ym = ([y, m]) => `${y}-${String(m + 1).padStart(2, '0')}`;
const decDays = []; for (let t = Date.UTC(2026, 11, 1); t < TEND; t += D) decDays.push(new Date(t).toISOString().slice(0, 10));
async function loadCoin(c) {
  const S = c + 'USDT', P = E.progress[c] = { m: 0 };
  const o = new Float32Array(N).fill(NaN), h = new Float32Array(N).fill(NaN), l = new Float32Array(N).fill(NaN), cl = new Float32Array(N).fill(NaN);
  const put = (txt) => { for (const ln of txt.split('\n')) { const a = ln.split(','); const t = +a[0]; if (!(t >= T0)) continue; const i = (t - T0) / M5; if (i < 0 || i >= N || i % 1) continue; o[i] = +a[1]; h[i] = +a[2]; l[i] = +a[3]; cl[i] = +a[4]; } };
  await pool(months, 6, async (mm) => { const t = await unz(`/data/futures/um/monthly/klines/${S}/5m/${S}-5m-${ym(mm)}.zip`); if (t) put(t); P.m++; });
  await pool(decDays, 4, async (d) => { const t = await unz(`/data/futures/um/daily/klines/${S}/5m/${S}-5m-${d}.zip`); if (t) put(t); });
  E.data[c] = { o, h, l, cl }; P.done = true;
}
E.loadAll = async () => { await pool(COINS, 3, loadCoin); E.loaded = true; };
// régimen por día: +1 si el último diario completo > SMA200 de los 200 anteriores (incluido), −1 si debajo, 0 si falta
function regimeByDay(c) {
  const { cl } = E.data[c], perDay = 288, nd = Math.floor(N / perDay), dc = new Float64Array(nd).fill(NaN);
  for (let d = 0; d < nd; d++) { for (let j = perDay - 1; j >= 0; j--) { const v = cl[d * perDay + j]; if (v === v) { dc[d] = v; break; } } }
  const reg = new Int8Array(nd);
  for (let d = 201; d < nd; d++) { let s = 0, ok = true; for (let k = d - 200; k < d; k++) { if (!(dc[k] === dc[k])) { ok = false; break; } s += dc[k]; }
    if (!ok) continue; const last = dc[d - 1], sma = s / 200; reg[d] = last > sma ? 1 : last < sma ? -1 : 0; }
  return reg;
}
// side −1 corto (sube d) / +1 largo (cae d); needReg = régimen requerido
function sim(c, d, H, side, needReg, reg) {
  const { o, h, l, cl } = E.data[c], tr = []; let busy = -1;
  for (let i = 12; i < N - H; i++) { if (i <= busy) continue; const ref = cl[i - 12]; if (!(ref === ref)) continue;
    const day = Math.floor(i / 288); if (reg[day] !== needReg) continue;
    const t = T0 + i * M5; if (t < DEV0) continue;
    const ex = cl[i + H]; if (!(ex === ex)) continue;
    if (side < 0) { const L = ref * (1 + d); if (h[i] > L && o[i] <= L) { tr.push({ c, t, r: L / ex - 1 - COST, day: Math.floor(t / D) }); busy = i + H; } }
    else { const L = ref * (1 - d); if (l[i] < L && o[i] >= L) { tr.push({ c, t, r: ex / L - 1 - COST, day: Math.floor(t / D) }); busy = i + H; } } }
  return tr;
}
// deriva: por cada trade, el promedio del mismo lado y H en todas las velas del mismo día y moneda (mismo régimen)
function drift(c, H, side, dayIdx) {
  const { cl } = E.data[c]; let s = 0, n = 0; const i0 = (dayIdx * D - T0) / M5;
  for (let i = i0; i < i0 + 288 && i < N - H; i++) { const a = cl[i], b = cl[i + H]; if (a === a && b === b) { s += side > 0 ? b / a - 1 : a / b - 1; n++; } }
  return n ? s / n - COST : NaN;
}
function boot(trs, B = 5000) { // p unilateral H0: media ≤ 0, remuestreo por conglomerados de día
  const by = new Map(); for (const x of trs) { if (!by.has(x.day)) by.set(x.day, []); by.get(x.day).push(x.r); }
  const groups = [...by.values()], G = groups.length; if (G < 5) return 1;
  const tot = trs.reduce((a, x) => a + x.r, 0) / trs.length; const cen = groups.map(g => g.map(v => v - tot));
  let ge = 0; for (let b = 0; b < B; b++) { let s = 0, n = 0; for (let k = 0; k < G; k++) { const g = cen[(Math.random() * G) | 0]; for (const v of g) { s += v; n++; } } if (s / n >= tot) ge++; }
  return (ge + 1) / (B + 1);
}
function summ(trs, withDrift, H, side) {
  const n = trs.length; if (!n) return { n: 0 };
  const w = trs.filter(x => x.r > 0), lo = trs.filter(x => x.r <= 0), ev = trs.reduce((a, x) => a + x.r, 0) / n;
  const gp = w.reduce((a, x) => a + x.r, 0), gl = -lo.reduce((a, x) => a + x.r, 0);
  const out = { n, days: new Set(trs.map(x => x.day)).size, wr: +(w.length / n * 100).toFixed(1), avgW: w.length ? +(gp / w.length * 100).toFixed(2) : 0,
    avgL: lo.length ? +(-gl / lo.length * 100).toFixed(2) : 0, ev: +(ev * 100).toFixed(3), pf: gl > 0 ? +(gp / gl).toFixed(2) : null, p: +boot(trs).toFixed(4) };
  if (withDrift) { let s = 0, k = 0; for (const x of trs) { const dr = drift(x.c, H, side, x.day); if (dr === dr) { s += x.r - dr; k++; } } out.excess = +(s / k * 100).toFixed(3); }
  return out;
}
E.TESTS = { 'S-d3-H1': [0.03, 12, -1, -1], 'S-d3-H4': [0.03, 48, -1, -1], 'S-d5-H1': [0.05, 12, -1, -1], 'S-d5-H4': [0.05, 48, -1, -1],
  'L-d3-H4-alc': [0.03, 48, 1, 1], 'L-d5-H4-alc': [0.05, 48, 1, 1] };
E.run = (period, ids) => { // period 'dev' | 'holdout'
  if (period === 'holdout') { E.holdoutOpened = (E.holdoutOpened || 0) + 1; E.holdoutLog = (E.holdoutLog || []).concat([{ at: new Date().toISOString(), ids }]); }
  const regs = {}; for (const c of COINS) regs[c] = regimeByDay(c);
  const res = {};
  for (const id of ids || Object.keys(E.TESTS)) { const [d, H, side, need] = E.TESTS[id]; let all = [];
    for (const c of COINS) all = all.concat(sim(c, d, H, side, need, regs[c]));
    const inP = all.filter(x => period === 'dev' ? x.t < HO0 : x.t >= HO0);
    res[id] = summ(inP, true, H, side);
    if (period === 'dev') { res[id].h1 = summ(inP.filter(x => x.t < HALF), false).ev; res[id].h2 = summ(inP.filter(x => x.t >= HALF), false).ev; }
    const byCoin = {}; for (const x of inP) (byCoin[x.c] = byCoin[x.c] || []).push(x.r);
    res[id].coinsPos = Object.values(byCoin).filter(a => a.reduce((s, v) => s + v, 0) > 0).length + '/' + Object.keys(byCoin).length;
  }
  E.last = res; return res;
};
E.regNow = () => { const o = {}; for (const c of COINS) { const r = regimeByDay(c); o[c] = r[r.length - 1]; } return o; };
})();

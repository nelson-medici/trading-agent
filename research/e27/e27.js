// E27 — alta frecuencia bidireccional top-down. Preregistro: engine/docs/prereg-e27-alta-frecuencia-bidireccional-20261210.md (commit 4a85aa4)
// Corre en una pestaña de data-api.binance.vision (fetch relativo). Solo desarrollo: no descarga el holdout (>= 2025-01-01).
(function (G) {
  const E = G.E27 = G.E27 || {};
  E.UA = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'LINK', 'AVAX', 'LTC', 'TRX', 'DOT'];
  E.UB = ['NEAR', 'INJ', 'OP', 'APT', 'FIL', 'ATOM', 'ARB', 'SUI'];
  E.SYMS = E.UA.concat(E.UB);
  E.START = Date.UTC(2022, 4, 1); E.DEV_FROM = Date.UTC(2023, 0, 1); E.DEV_END = Date.UTC(2025, 0, 1);
  const M5 = 300e3, H4 = 4 * 3600e3, D = 864e5;
  E.data = E.data || {}; E.status = E.status || {};
  const MAKER = 0.0002, TAKER = 0.0005, SLIP = 0.0002, FUND = 0.00005, SPOT = 0.001;

  async function series(sym, from, to) {
    const t = [], o = [], h = [], l = [], c = [];
    let s = from;
    while (s < to) {
      let r, k = 0;
      for (;;) { try { r = await fetch(`/api/v3/klines?symbol=${sym}USDT&interval=5m&startTime=${s}&endTime=${to - 1}&limit=1000`); if (r.status === 200) break; } catch (e) {} if (++k > 6) throw new Error('fetch ' + sym); await new Promise(z => setTimeout(z, 1500 * k)); }
      const a = await r.json(); if (!a.length) break;
      for (const x of a) { if (x[0] >= to) continue; t.push(x[0]); o.push(+x[1]); h.push(+x[2]); l.push(+x[3]); c.push(+x[4]); }
      s = a[a.length - 1][0] + M5;
    }
    return { t: Float64Array.from(t), o: Float64Array.from(o), h: Float64Array.from(h), l: Float64Array.from(l), c: Float64Array.from(c) };
  }
  // Caché en IndexedDB (sobrevive si se cierra la pestaña).
  function idb() { return new Promise((ok, ko) => { const r = indexedDB.open('e27', 1); r.onupgradeneeded = () => r.result.createObjectStore('k'); r.onsuccess = () => ok(r.result); r.onerror = () => ko(r.error); }); }
  async function idbGet(k) { const db = await idb(); return new Promise(ok => { const q = db.transaction('k').objectStore('k').get(k); q.onsuccess = () => ok(q.result); q.onerror = () => ok(undefined); }); }
  async function idbPut(k, v) { const db = await idb(); return new Promise(ok => { const t = db.transaction('k', 'readwrite'); t.objectStore('k').put(v, k); t.oncomplete = () => ok(true); t.onerror = () => ok(false); }); }
  E.download = async function () {
    E.status = { done: [], err: [] };
    await Promise.all([0, 1, 2].map(async w => {
      for (let i = w; i < E.SYMS.length; i += 3) {
        const s = E.SYMS[i];
        if (E.data[s]) { E.status.done.push(s); continue; }
        try { const key = s + '-' + E.START + '-' + E.DEV_END; let X = await idbGet(key); if (!X) { X = await series(s, E.START, E.DEV_END); await idbPut(key, X); } E.data[s] = X; E.status.done.push(s); } catch (e) { E.status.err.push(String(e)); delete E.data[s]; }
      }
    }));
    E.status.ok = true;
  };

  function emaArr(x, p) { const o = new Float64Array(x.length); const k = 2 / (p + 1); let e = x[0]; for (let i = 0; i < x.length; i++) { e = i ? x[i] * k + e * (1 - k) : x[0]; o[i] = i < p - 1 ? NaN : e; } return o; }
  function smaArr(x, p) { const o = new Float64Array(x.length).fill(NaN); let s = 0; for (let i = 0; i < x.length; i++) { s += x[i]; if (i >= p) s -= x[i - p]; if (i >= p - 1) o[i] = s / p; } return o; }
  function rsiArr(c, p) { const o = new Float64Array(c.length).fill(NaN); let g = 0, l = 0; for (let i = 1; i < c.length; i++) { const d = c[i] - c[i - 1], u = Math.max(d, 0), n = Math.max(-d, 0); if (i <= p) { g += u / p; l += n / p; if (i === p) o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } else { g = (g * (p - 1) + u) / p; l = (l * (p - 1) + n) / p; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } } return o; }
  function atrArr(X, p) { const n = X.c.length, o = new Float64Array(n).fill(NaN); let a = 0; for (let i = 1; i < n; i++) { const tr = Math.max(X.h[i] - X.l[i], Math.abs(X.h[i] - X.c[i - 1]), Math.abs(X.l[i] - X.c[i - 1])); if (i <= p) { a += tr / p; if (i === p) o[i] = a; } else { a = (a * (p - 1) + tr) / p; o[i] = a; } } return o; }
  // Cierres de buckets (4h / 1d) a partir de 5m; mapa bucket -> índice en arreglo de cierres.
  function buckets(X, size) { const key = [], cl = []; let cur = -1; for (let i = 0; i < X.t.length; i++) { const b = Math.floor(X.t[i] / size); if (b !== cur) { key.push(b); cl.push(X.c[i]); cur = b; } else cl[cl.length - 1] = X.c[i]; } return { key, cl: Float64Array.from(cl) }; }

  function agg(X, size) { const t = [], o = [], h = [], l = [], c = []; let cur = -1; for (let i = 0; i < X.t.length; i++) { const b = Math.floor(X.t[i] / size) * size; if (b !== cur) { t.push(b); o.push(X.o[i]); h.push(X.h[i]); l.push(X.l[i]); c.push(X.c[i]); cur = b; } else { const k = t.length - 1; if (X.h[i] > h[k]) h[k] = X.h[i]; if (X.l[i] < l[k]) l[k] = X.l[i]; c[k] = X.c[i]; } } return { t: Float64Array.from(t), o: Float64Array.from(o), h: Float64Array.from(h), l: Float64Array.from(l), c: Float64Array.from(c), step: size }; }
  E.series = function (s, tf) { const X = E.data[s]; if (!X) return null; X.step = M5; if (tf === '5m') return X; return X.h1 || (X.h1 = agg(X, 3600e3)); };
  E.prep = function (X) {
    if (X.ind) return X.ind; const STEP = X.step;
    const n = X.c.length, ema20 = emaArr(X.c, 20), atr = atrArr(X, 14), rsi = rsiArr(X.c, 7);
    const b4 = buckets(X, H4), e50 = emaArr(b4.cl, 50), bd = buckets(X, D), s200 = smaArr(bd.cl, 200);
    const pos4 = new Map(b4.key.map((k, i) => [k, i])), posd = new Map(bd.key.map((k, i) => [k, i]));
    const reg = new Int8Array(n), hi12 = new Float64Array(n).fill(NaN), lo12 = new Float64Array(n).fill(NaN);
    for (let i = 0; i < n; i++) {
      const tc = X.t[i] + STEP; // cierre de la vela i = momento de decisión
      const i4 = pos4.get(Math.floor(tc / H4) - 1), id = posd.get(Math.floor(tc / D) - 1);
      if (i4 !== undefined && id !== undefined && !isNaN(e50[i4]) && !isNaN(s200[id])) {
        const up = bd.cl[id] > s200[id] && b4.cl[i4] > e50[i4], dn = bd.cl[id] < s200[id] && b4.cl[i4] < e50[i4];
        reg[i] = up ? 1 : dn ? -1 : 0;
      }
      if (i >= 12) { let mh = -Infinity, ml = Infinity; for (let j = i - 12; j < i; j++) { if (X.h[j] > mh) mh = X.h[j]; if (X.l[j] < ml) ml = X.l[j]; } hi12[i] = mh; lo12[i] = ml; }
    }
    return (X.ind = { ema20, atr, rsi, reg, hi12, lo12 });
  };

  // Señal: devuelve +1/-1/0 según gatillo y régimen.
  function signal(X, I, i, trig, rmode) {
    const c = X.c[i], a = I.atr[i]; if (!(a > 0) || isNaN(I.ema20[i])) return 0;
    let L = false, S = false;
    if (trig === 'P1' || trig === 'P2') { const k = trig === 'P1' ? 1 : 2; L = c < I.ema20[i] - k * a; S = c > I.ema20[i] + k * a; }
    else if (trig === 'P3') { L = I.rsi[i] < 20; S = I.rsi[i] > 80; }
    else if (trig === 'C1') { L = c > I.hi12[i]; S = c < I.lo12[i]; }
    if (rmode === 'R1') { const r = I.reg[i]; if (r === 1 && L) return 1; if (r === -1 && S) return -1; return 0; }
    return L ? 1 : S ? -1 : 0;
  }

  E.simulate = function (cfg, spot) {
    const { rmode, trig, a: ta, b: sb, tf, univ } = cfg, out = [];
    let sig = 0, fill = 0;
    for (const s of (univ === 'B' ? E.UB : E.UA)) {
      const X = E.series(s, tf); if (!X) continue; const I = E.prep(X), n = X.c.length, STEP = X.step;
      let i = 0;
      while (i < n - 52) {
        if (X.t[i] + STEP < E.DEV_FROM || X.t[i] >= E.DEV_END) { i++; continue; }
        const d = signal(X, I, i, trig, rmode); if (!d) { i++; continue; }
        sig++;
        const lim = X.c[i], a = I.atr[i]; let j = -1;
        for (let k = i + 1; k <= i + 3; k++) { if (d === 1 ? X.l[k] < lim : X.h[k] > lim) { j = k; break; } }
        if (j < 0) { i += 4; continue; }
        fill++;
        const tp = lim + d * ta * a, sl = lim - d * sb * a; let ex = NaN, kind = '', e = j;
        if (d === 1 ? X.l[j] <= sl : X.h[j] >= sl) { ex = sl; kind = 'sl'; }
        else for (e = j + 1; e <= j + 48; e++) {
          if (d === 1 ? X.l[e] <= sl : X.h[e] >= sl) { ex = sl; kind = 'sl'; break; }
          if (d === 1 ? X.h[e] > tp : X.l[e] < tp) { ex = tp; kind = 'tp'; break; }
          if (e === j + 48) { ex = X.c[e]; kind = 'time'; break; }
        }
        const gross = d * (ex - lim) / lim;
        const cost = spot ? (SPOT * 2 + (kind === 'tp' ? 0 : SLIP)) : (MAKER + (kind === 'tp' ? MAKER : TAKER + SLIP) + FUND);
        out.push({ day: Math.floor(X.t[j] / D), y: new Date(X.t[j]).getUTCFullYear(), s, r: gross - cost, side: d, kind });
        i = Math.max(e, j) + 1;
      }
    }
    return { trades: out, sig, fill };
  };

  function pOne(t) { const z = Math.abs(t), u = 1 / (1 + 0.2316419 * z), d = 0.3989423 * Math.exp(-z * z / 2); const q = d * u * (0.3193815 + u * (-0.3565638 + u * (1.781478 + u * (-1.821256 + u * 1.330274)))); return t > 0 ? q : 1 - q; }
  E.stats = function (res) {
    const T = res.trades, n = T.length, days = Math.round((E.DEV_END - E.DEV_FROM) / D), d0 = Math.floor(E.DEV_FROM / D);
    if (!n) return { n: 0 };
    const daily = new Float64Array(days); let w = 0, sw = 0, sl = 0, gp = 0, gl = 0; const yr = {}, coin = {}, side = { 1: [0, 0], '-1': [0, 0] };
    for (const x of T) { if (x.day - d0 >= 0 && x.day - d0 < days) daily[x.day - d0] += x.r; if (x.r > 0) { w++; sw += x.r; gp += x.r; } else { sl += x.r; gl -= x.r; } (yr[x.y] = yr[x.y] || [0, 0]); yr[x.y][0] += x.r; yr[x.y][1]++; (coin[x.s] = coin[x.s] || 0); coin[x.s] += x.r; side[x.side][0] += x.r; side[x.side][1]++; }
    let m = 0; for (const v of daily) m += v; m /= days; let v2 = 0; for (const v of daily) v2 += (v - m) ** 2; const sd = Math.sqrt(v2 / (days - 1)), se = sd / Math.sqrt(days), t = m / se;
    const aw = w ? sw / w : 0, al = n - w ? -sl / (n - w) : 0;
    return { n, tpd: +(n / days).toFixed(2), fillRate: +(res.fill / res.sig).toFixed(2), wr: +(w / n).toFixed(3), avgW: +(aw * 100).toFixed(3), avgL: +(al * 100).toFixed(3), beWR: +(al / (aw + al)).toFixed(3), ev: +(100 * (gp - gl) / n).toFixed(4), pf: +(gl ? gp / gl : 99).toFixed(3), dayMu: +(100 * m).toFixed(4), dayLo: +(100 * (m - 1.96 * se)).toFixed(4), t: +t.toFixed(2), p: pOne(t), y23: yr[2023] ? +(100 * yr[2023][0] / yr[2023][1]).toFixed(4) : null, y24: yr[2024] ? +(100 * yr[2024][0] / yr[2024][1]).toFixed(4) : null, coinsPos: Object.values(coin).filter(v => v > 0).length, longEv: side[1][1] ? +(100 * side[1][0] / side[1][1]).toFixed(4) : null, shortEv: side['-1'][1] ? +(100 * side['-1'][0] / side['-1'][1]).toFixed(4) : null, nShort: side['-1'][1] };
  };

  const D24 = Math.floor(Date.UTC(2024, 0, 1) / D);
  E.coinAgg = function (res) { const o = {}; for (const x of res.trades) { const c = o[x.s] || (o[x.s] = { n23: 0, s23: 0, d24: new Float64Array(366), n24: 0, gp: 0, gl: 0 }); if (x.y === 2023) { c.n23++; c.s23 += x.r; } else if (x.y === 2024) { c.n24++; c.d24[x.day - D24] += x.r; if (x.r > 0) c.gp += x.r; else c.gl -= x.r; } } return o; };
  E.router = function (univ) {
    const pick = {}, day = new Float64Array(366); let n = 0, gp = 0, gl = 0;
    for (const s of (univ === 'B' ? E.UB : E.UA)) {
      let best = null, bev = 0;
      for (const id in E.cache) { if (!id.startsWith(univ + '-')) continue; const c = E.cache[id][s]; if (!c || c.n23 < 30) continue; const ev = c.s23 / c.n23; if (ev > bev) { bev = ev; best = id; } }
      if (!best) continue; pick[s] = best + ' (ev23 ' + (100 * bev).toFixed(3) + ')';
      const c = E.cache[best][s]; n += c.n24; gp += c.gp; gl += c.gl; for (let k = 0; k < 366; k++) day[k] += c.d24[k];
    }
    let m = 0; for (const v of day) m += v; m /= 366; let v2 = 0; for (const v of day) v2 += (v - m) ** 2; const se = Math.sqrt(v2 / 365) / Math.sqrt(366), t = se ? m / se : 0;
    return { id: 'RT-' + univ, univ, tf: 'router', n, tpd: +(n / 366).toFixed(2), ev: n ? +(100 * (gp - gl) / n).toFixed(4) : null, pf: gl ? +(gp / gl).toFixed(3) : null, dayMu: +(100 * m).toFixed(4), dayLo: +(100 * (m - 1.96 * se)).toFixed(4), t: +t.toFixed(2), p: pOne(t), pick };
  };

  E.run = function () {
    const R = []; E.cache = {};
    for (const univ of ['A', 'B']) for (const tf of ['5m', '1h']) for (const rmode of ['R1', 'R0']) for (const trig of ['P1', 'P2', 'P3', 'C1']) for (const a of [0.5, 1, 2]) for (const b of [1, 2, 3]) {
      const cfg = { rmode, trig, a, b, tf, univ }; E.lastSim = E.simulate(cfg, false); const st = E.stats(E.lastSim);
      const id = `${univ}-${tf}-${rmode}-${trig}-a${a}-b${b}`;
      R.push({ id, univ, tf, ...st });
      E.cache[id] = E.coinAgg(E.lastSim);
    }
    for (const univ of ['A', 'B']) R.push(E.router(univ));
    // BH q=0.05
    const ps = R.map((r, i) => [r.p ?? 1, i]).sort((x, y) => x[0] - y[0]); const m = ps.length; let kmax = -1;
    ps.forEach(([p], k) => { if (p <= 0.05 * (k + 1) / m) kmax = k; });
    R.forEach(r => r.bh = false); for (let k = 0; k <= kmax; k++) R[ps[k][1]].bh = true;
    R.forEach(r => { if (r.tf === 'router') { r.accept = !!(r.bh && r.pf > 1.10 && r.tpd >= 1); return; } r.accept = !!(r.bh && r.pf > 1.10 && r.tpd >= (r.tf === '1h' ? 1 : 3) && r.y23 > 0 && r.y24 > 0 && r.coinsPos >= (r.univ === 'B' ? 5 : 7)); });
    E.results = R; return R.length;
  };
})(window);

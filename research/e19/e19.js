// E19 — "menos trades, más grandes". Preregistro: engine/docs/prereg-e19-menos-trades-mas-grandes-20261209.md
// Corre en el navegador sobre data-api.binance.vision (fetch relativo) o en node con datos inyectados (E.data).
(function (G) {
  const E = {};
  E.SYMS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'LINK', 'AVAX', 'LTC'];
  E.START = Date.UTC(2021, 0, 1);
  E.END = Date.UTC(2026, 11, 8);
  E.DEV_FROM = Date.UTC(2021, 2, 1);
  E.DEV_END = Date.UTC(2024, 6, 1);   // entradas < DEV_END = desarrollo; >= holdout
  E.M15 = 15 * 60e3; E.H = 3600e3; E.H4 = 4 * 3600e3; E.D = 864e5;
  E.COST = 0.0025;
  E.data = {}; E.status = {}; E.holdoutAccess = [];

  // ---------- descarga ----------
  E.fetchSeries = async function (sym, tf, step) {
    const out = { t: [], o: [], h: [], l: [], c: [], v: [] };
    let s = E.START;
    while (s < E.END) {
      let r, tries = 0;
      while (true) {
        try {
          r = await fetch(`/api/v3/klines?symbol=${sym}USDT&interval=${tf}&startTime=${s}&endTime=${E.END - 1}&limit=1000`);
          if (r.status === 200) break;
        } catch (e) {}
        if (++tries > 6) throw new Error('fetch fail ' + sym + tf + ' ' + (r && r.status));
        await new Promise(z => setTimeout(z, 2000 * tries));
      }
      const k = await r.json();
      if (!k.length) break;
      for (const x of k) {
        if (x[6] >= E.END) continue;
        out.t.push(x[0]); out.o.push(+x[1]); out.h.push(+x[2]); out.l.push(+x[3]); out.c.push(+x[4]); out.v.push(+x[5]);
      }
      s = k[k.length - 1][0] + step;
    }
    return out;
  };
  E.download = async function () {
    E.status = { done: 0, err: [] };
    for (const s of E.SYMS) {
      try {
        const m15 = await E.fetchSeries(s, '15m', E.M15);
        const h1 = await E.fetchSeries(s, '1h', E.H);
        E.data[s] = { m15, h1 };
      } catch (e) { E.status.err.push(String(e)); }
      E.status.done++;
    }
    E.status.ok = true;
  };

  // ---------- indicadores ----------
  function ema(x, p) { const o = new Array(x.length); const k = 2 / (p + 1); let e = x[0]; for (let i = 0; i < x.length; i++) { e = i ? x[i] * k + e * (1 - k) : x[0]; o[i] = i < p - 1 ? NaN : e; } return o; }
  function sma(x, p) { const o = new Array(x.length).fill(NaN); let s = 0; for (let i = 0; i < x.length; i++) { s += x[i]; if (i >= p) s -= x[i - p]; if (i >= p - 1) o[i] = s / p; } return o; }
  function rsi(c, p) {
    const o = new Array(c.length).fill(NaN); let g = 0, l = 0;
    for (let i = 1; i < c.length; i++) {
      const d = c[i] - c[i - 1], up = Math.max(d, 0), dn = Math.max(-d, 0);
      if (i <= p) { g += up / p; l += dn / p; if (i === p) o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); }
      else { g = (g * (p - 1) + up) / p; l = (l * (p - 1) + dn) / p; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); }
    }
    return o;
  }
  function atr(D, p) {
    const o = new Array(D.c.length).fill(NaN); let a = 0;
    for (let i = 1; i < D.c.length; i++) {
      const tr = Math.max(D.h[i] - D.l[i], Math.abs(D.h[i] - D.c[i - 1]), Math.abs(D.l[i] - D.c[i - 1]));
      if (i <= p) { a += tr / p; if (i === p) o[i] = a; } else { a = (a * (p - 1) + tr) / p; o[i] = a; }
    }
    return o;
  }
  function adx(D, p) {
    const n = D.c.length, o = new Array(n).fill(NaN); let tr = 0, pd = 0, md = 0, ax = 0, cnt = 0;
    for (let i = 1; i < n; i++) {
      const up = D.h[i] - D.h[i - 1], dn = D.l[i - 1] - D.l[i];
      const pdm = up > dn && up > 0 ? up : 0, mdm = dn > up && dn > 0 ? dn : 0;
      const t = Math.max(D.h[i] - D.l[i], Math.abs(D.h[i] - D.c[i - 1]), Math.abs(D.l[i] - D.c[i - 1]));
      if (i <= p) { tr += t; pd += pdm; md += mdm; } else { tr = tr - tr / p + t; pd = pd - pd / p + pdm; md = md - md / p + mdm; }
      if (i >= p) {
        const pdi = 100 * pd / tr, mdi = 100 * md / tr, dx = (pdi + mdi) ? 100 * Math.abs(pdi - mdi) / (pdi + mdi) : 0;
        if (cnt < p) { ax += dx / p; cnt++; if (cnt === p) o[i] = ax; } else { ax = (ax * (p - 1) + dx) / p; o[i] = ax; }
      }
    }
    return o;
  }
  function agg4h(h1) {
    const o = { t: [], o: [], h: [], l: [], c: [], v: [] }; let cur = -1, n = 0;
    for (let i = 0; i < h1.t.length; i++) {
      const b = Math.floor(h1.t[i] / E.H4) * E.H4;
      if (b !== cur) {
        if (cur >= 0 && n < 4) { for (const k in o) o[k].pop(); } // descarta 4h incompletas
        cur = b; n = 0; o.t.push(b); o.o.push(h1.o[i]); o.h.push(h1.h[i]); o.l.push(h1.l[i]); o.c.push(h1.c[i]); o.v.push(h1.v[i]);
      } else { const j = o.t.length - 1; o.h[j] = Math.max(o.h[j], h1.h[i]); o.l[j] = Math.min(o.l[j], h1.l[i]); o.c[j] = h1.c[i]; o.v[j] += h1.v[i]; }
      n++;
    }
    return o;
  }
  // índice de la última vela cerrada (t + dur <= T) en una serie, puntero monótono
  function closedIdx(S, dur) { let j = -1; return T => { while (j + 1 < S.t.length && S.t[j + 1] + dur <= T) j++; return j; }; }

  function prep(sym) {
    const d = E.data[sym]; if (!d || d._p) return d;
    const m = d.m15, h = d.h1, f = agg4h(h);
    m.e10 = ema(m.c, 10); m.rsi = rsi(m.c, 14); m.vs = sma(m.v, 20);
    h.e10 = ema(h.c, 10); h.e20 = ema(h.c, 20); h.e50 = ema(h.c, 50); h.rsi = rsi(h.c, 14); h.atr = atr(h, 14); h.adx = adx(h, 14); h.vs = sma(h.v, 20);
    const m12 = ema(h.c, 12), m26 = ema(h.c, 26); h.macd = h.c.map((_, i) => m12[i] - m26[i]);
    const mv = h.macd.map(x => isNaN(x) ? 0 : x); const sg = ema(mv, 9); h.sig = sg;
    f.e20 = ema(f.c, 20); f.e50 = ema(f.c, 50); f.e200 = ema(f.c, 200); f.rsi = rsi(f.c, 14); f.atr = atr(f, 14);
    d.h4 = f; d._p = true; return d;
  }

  // ---------- simulación ----------
  // bars: serie donde se simula; i0: índice de la vela de entrada (apertura); side ±1
  function simFixed(S, i0, side, stop, tgtR, maxBars) {
    const en = S.o[i0], risk = Math.abs(en - stop) / en;
    if (!(risk >= 0.006 && risk <= 0.04)) return null;
    const tgt = en + side * tgtR * Math.abs(en - stop);
    for (let i = i0; i < Math.min(S.t.length, i0 + maxBars); i++) {
      if (side > 0) { if (S.l[i] <= stop) return { i, ex: stop, why: 'stop' }; if (S.h[i] >= tgt) return { i, ex: tgt, why: 'tgt' }; }
      else { if (S.h[i] >= stop) return { i, ex: stop, why: 'stop' }; if (S.l[i] <= tgt) return { i, ex: tgt, why: 'tgt' }; }
    }
    const i = Math.min(S.t.length, i0 + maxBars) - 1; return { i, ex: S.c[i], why: 'time' };
  }
  function simTrail(S, i0, side, maxBars) {
    const en = S.o[i0], a = S.atr[i0 - 1]; let stop = en - side * 2 * a;
    const risk = Math.abs(en - stop) / en; if (!(risk >= 0.006 && risk <= 0.04)) return null;
    let best = en;
    for (let i = i0; i < Math.min(S.t.length, i0 + maxBars); i++) {
      if (side > 0 ? S.l[i] <= stop : S.h[i] >= stop) return { i, ex: stop, why: 'stop' };
      best = side > 0 ? Math.max(best, S.c[i]) : Math.min(best, S.c[i]);
      const at = S.atr[i]; const ns = best - side * 3 * at; stop = side > 0 ? Math.max(stop, ns) : Math.min(stop, ns);
    }
    const i = Math.min(S.t.length, i0 + maxBars) - 1; return { i, ex: S.c[i], why: 'time' };
  }

  // ---------- candidatos ----------
  function genA(sym, side, tgtR) {
    const d = prep(sym), m = d.m15, h = d.h1, f = d.h4, out = [];
    const ih = closedIdx(h, E.H), i4 = closedIdx(f, E.H4); let busy = -1;
    for (let i = 20; i < m.t.length - 1; i++) {
      const T = m.t[i] + E.M15, a = ih(T), b = i4(T); if (a < 60 || b < 60 || i <= busy) continue;
      const trend4 = side > 0 ? (f.e20[b] > f.e50[b] && f.c[b] > f.e50[b]) : (f.e20[b] < f.e50[b] && f.c[b] < f.e50[b]);
      if (!trend4) continue;
      let touch = false; for (let k = a - 2; k <= a; k++) if (side > 0 ? h.l[k] <= h.e20[k] : h.h[k] >= h.e20[k]) touch = true;
      if (!touch || !(side > 0 ? h.c[a] > h.e50[a] : h.c[a] < h.e50[a])) continue;
      const cross = side > 0 ? (m.c[i - 1] <= m.e10[i - 1] && m.c[i] > m.e10[i] && m.rsi[i - 1] <= 50 && m.rsi[i] > 50)
                             : (m.c[i - 1] >= m.e10[i - 1] && m.c[i] < m.e10[i] && m.rsi[i - 1] >= 50 && m.rsi[i] < 50);
      if (!cross) continue;
      let st = side > 0 ? Infinity : -Infinity; for (let k = i - 7; k <= i; k++) st = side > 0 ? Math.min(st, m.l[k]) : Math.max(st, m.h[k]);
      const r = simFixed(m, i + 1, side, st, tgtR, 48 * 4); if (!r) continue;
      out.push({ sym, t: m.t[i + 1], ret: side * (r.ex / m.o[i + 1] - 1), why: r.why }); busy = r.i;
    }
    return out;
  }
  function genB(sym, need) { // need = 7 (todas las otras) o 5
    const d = prep(sym), h = d.h1, f = d.h4, out = []; const i4 = closedIdx(f, E.H4); let busy = -1;
    for (let i = 400; i < h.t.length - 1; i++) {
      if (i <= busy) continue;
      if (!(h.e10[i - 1] <= h.e20[i - 1] && h.e10[i] > h.e20[i])) continue; // (5) gatillo
      const b = i4(h.t[i] + E.H); if (b < 60) continue;
      let c1 = false; for (let k = b - 5; k <= b; k++) if (f.rsi[k] < 35) c1 = true;
      let lo1 = Infinity, j1 = -1, lo0 = Infinity, j0 = -1;
      for (let k = i - 11; k <= i; k++) if (h.l[k] < lo1) { lo1 = h.l[k]; j1 = k; }
      for (let k = i - 23; k <= i - 12; k++) if (h.l[k] < lo0) { lo0 = h.l[k]; j0 = k; }
      const c2 = lo1 < lo0 && h.rsi[j1] > h.rsi[j0];
      let lo14 = Infinity; for (let k = i - 14 * 24 + 1; k <= i; k++) lo14 = Math.min(lo14, h.l[k]);
      const c3 = lo1 <= lo14 * 1.015;
      let c4 = false; for (let k = i - 11; k <= i; k++) if (h.c[k] < h.e10[k] - h.atr[k]) c4 = true;
      const c6 = h.v[i] > h.vs[i], c7 = h.adx[i] > 25, c8 = h.macd[i] > h.sig[i];
      const cnt = [c1, c2, c3, c4, c6, c7, c8].filter(Boolean).length; if (cnt < need) continue;
      let st = Infinity; for (let k = i - 23; k <= i; k++) st = Math.min(st, h.l[k]);
      const r = simFixed(h, i + 1, 1, st, 2, 72); if (!r) continue;
      out.push({ sym, t: h.t[i + 1], ret: r.ex / h.o[i + 1] - 1, why: r.why }); busy = r.i;
    }
    return out;
  }
  function genC1(sym) {
    const d = prep(sym), m = d.m15, out = []; let busy = -1;
    for (let i = 30; i < m.t.length - 1; i++) {
      if (i <= busy) continue;
      let hi = -Infinity, lo = Infinity; for (let k = i - 10; k < i; k++) { hi = Math.max(hi, m.h[k]); lo = Math.min(lo, m.l[k]); }
      if (!(m.c[i] > hi && m.v[i] >= 1.5 * m.vs[i])) continue;
      const r = simFixed(m, i + 1, 1, Math.min(lo, m.l[i]), 2, 96); if (!r) continue;
      out.push({ sym, t: m.t[i + 1], ret: r.ex / m.o[i + 1] - 1, why: r.why }); busy = r.i;
    }
    return out;
  }
  function genC2(sym, side) {
    const d = prep(sym), f = d.h4, out = []; let busy = -1;
    for (let i = 210; i < f.t.length - 1; i++) {
      if (i <= busy) continue;
      let hi = -Infinity, lo = Infinity; for (let k = i - 20; k < i; k++) { hi = Math.max(hi, f.h[k]); lo = Math.min(lo, f.l[k]); }
      const sig = side > 0 ? (f.c[i] > hi && f.c[i] > f.e200[i]) : (f.c[i] < lo && f.c[i] < f.e200[i]);
      if (!sig) continue;
      const r = simTrail(f, i + 1, side, 180); if (!r) continue;
      out.push({ sym, t: f.t[i + 1], ret: side * (r.ex / f.o[i + 1] - 1), why: r.why }); busy = r.i;
    }
    return out;
  }
  E.CANDS = {
    'A-L2': s => genA(s, 1, 2), 'A-L3': s => genA(s, 1, 3), 'A-S2': s => genA(s, -1, 2), 'A-S3': s => genA(s, -1, 3),
    'B8': s => genB(s, 7), 'B6': s => genB(s, 5), 'C1': s => genC1(s), 'C2-L': s => genC2(s, 1), 'C2-S': s => genC2(s, -1),
  };

  // ---------- estadística ----------
  function rng(seed) { let x = seed >>> 0; return () => { x ^= x << 13; x >>>= 0; x ^= x >> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }
  function wilson(k, n) { if (!n) return [NaN, NaN]; const z = 1.96, p = k / n, d = 1 + z * z / n, c = p + z * z / (2 * n), s = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)); return [(c - s) / d, (c + s) / d]; }
  E.stats = function (trades, cost) {
    const r = trades.map(x => x.ret - cost), n = r.length; if (!n) return { n: 0 };
    const w = r.filter(x => x > 0), l = r.filter(x => x <= 0), sw = w.reduce((a, b) => a + b, 0), sl = -l.reduce((a, b) => a + b, 0);
    const ev = r.reduce((a, b) => a + b, 0) / n;
    let eq = 0, pk = 0, dd = 0; const srt = trades.map((x, i) => [x.t, r[i]]).sort((a, b) => a[0] - b[0]);
    for (const [, x] of srt) { eq += x; pk = Math.max(pk, eq); dd = Math.max(dd, pk - eq); }
    const byDay = {}; trades.forEach((x, i) => { const k = Math.floor(x.t / E.D); (byDay[k] = byDay[k] || []).push(r[i]); });
    const days = Object.values(byDay), R = rng(19), B = 2000; let le = 0;
    for (let b = 0; b < B; b++) { let s = 0, c = 0; for (let j = 0; j < days.length; j++) { const g = days[Math.floor(R() * days.length)]; for (const x of g) { s += x; c++; } } if (s / c <= 0) le++; }
    const wi = wilson(w.length, n);
    return { n, win: +(w.length / n * 100).toFixed(1), wci: [+(wi[0] * 100).toFixed(1), +(wi[1] * 100).toFixed(1)],
      avgW: +(sw / (w.length || 1) * 100).toFixed(2), avgL: +(-sl / (l.length || 1) * 100).toFixed(2), ev: +(ev * 100).toFixed(3),
      pf: +(sl ? sw / sl : 99).toFixed(2), dd: +(dd * 100).toFixed(1), p: +((le + 1) / (B + 1)).toFixed(4),
      tgt: trades.filter(x => x.why === 'tgt').length };
  };
  function bh(ps, q) { const o = ps.map((p, i) => [p, i]).sort((a, b) => a[0] - b[0]); const m = ps.length; let kmax = -1; o.forEach(([p], k) => { if (p <= q * (k + 1) / m) kmax = k; }); const pass = new Array(m).fill(false); for (let k = 0; k <= kmax; k++) pass[o[k][1]] = true; return pass; }

  E.trades = {};
  E.runAll = function () { for (const c in E.CANDS) { E.trades[c] = []; for (const s of E.SYMS) if (E.data[s]) E.trades[c].push(...E.CANDS[c](s)); } return Object.fromEntries(Object.entries(E.trades).map(([k, v]) => [k, v.length])); };
  E.dev = function (cost) {
    cost = cost == null ? E.COST : cost; const names = Object.keys(E.trades), res = {};
    for (const c of names) res[c] = E.stats(E.trades[c].filter(x => x.t >= E.DEV_FROM && x.t < E.DEV_END), cost);
    const pass = bh(names.map(c => res[c].p ?? 1), 0.05);
    names.forEach((c, i) => { const r = res[c]; r.bh = pass[i]; r.pass = pass[i] && r.n >= 30 && r.ev > 0 && r.pf > 1.1; });
    return res;
  };
  E.perSym = function (c, cost) { cost = cost == null ? E.COST : cost; const o = {}; for (const s of E.SYMS) { const st = E.stats(E.trades[c].filter(x => x.sym === s && x.t >= E.DEV_FROM && x.t < E.DEV_END), cost); o[s] = [st.n, st.ev, st.pf]; } return o; };
  E.unseal = function (cands, cost) {
    cost = cost == null ? E.COST : cost; E.holdoutAccess.push({ at: new Date().toISOString(), cands });
    const k = cands.length, o = {};
    for (const c of cands) { const r = E.stats(E.trades[c].filter(x => x.t >= E.DEV_END), cost); r.pass = r.n >= 20 && r.ev > 0 && r.pf > 1.1 && r.p < 0.05 / k; o[c] = r; }
    return o;
  };
  G.E19 = E;
})(typeof window !== 'undefined' ? window : globalThis);

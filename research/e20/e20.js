// E20 — momentum transversal semanal. Preregistro: engine/docs/prereg-e20-momentum-transversal-20261209.md
// Requiere window.E19 con E19.data[sym].h1 cargado (20 monedas).
(function (G) {
  const E = {}, D = 864e5;
  E.SYMS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'LINK', 'AVAX', 'LTC', 'DOT', 'ATOM', 'NEAR', 'TRX', 'UNI', 'FIL', 'ETC', 'BCH', 'XLM', 'ALGO'];
  E.DEV_FROM = Date.UTC(2021, 2, 1); E.DEV_END = Date.UTC(2024, 6, 1); E.END = Date.UTC(2026, 11, 8);
  E.SIDE = 0.00125; E.K = 3; E.access = [];
  E.build = function (src) {
    const close = {}; // close[sym][dayIndex] = cierre diario UTC
    for (const s of E.SYMS) {
      const h = src[s].h1, m = new Map();
      for (let i = 0; i < h.t.length; i++) { const d = Math.floor(h.t[i] / D); m.set(d, h.c[i]); } // último cierre del día
      close[s] = m;
    }
    E.close = close;
  };
  const px = (s, d) => E.close[s].get(d);
  function sma200(d) { let sum = 0, n = 0; for (let k = d - 199; k <= d; k++) { const v = px('BTC', k); if (v != null) { sum += v; n++; } } return n >= 190 ? sum / n : NaN; }
  E.run = function (L, filt) {
    const weeks = []; let held = [];
    // primer lunes >= 2021-02-01 para calentar L
    let mon = Math.floor(Date.UTC(2021, 1, 1) / D); while (new Date(mon * D).getUTCDay() !== 1) mon++;
    for (; (mon + 7) * D <= E.END; mon += 7) {
      const d0 = mon - 1, d1 = mon + 6; // cierre domingo previo → cierre domingo siguiente
      const ranks = [];
      for (const s of E.SYMS) { const a = px(s, d0), b = px(s, d0 - L), c = px(s, d1); if (a && b && c) ranks.push([s, a / b - 1, c / a - 1]); }
      if (ranks.length < 10) { held = []; continue; }
      const ew = ranks.reduce((x, r) => x + r[2], 0) / ranks.length;
      let pick = [];
      const risk = !filt || px('BTC', d0) > sma200(d0);
      if (risk) pick = ranks.slice().sort((x, y) => y[1] - x[1]).slice(0, E.K);
      const names = pick.map(r => r[0]);
      const changed = names.filter(n => !held.includes(n)).length + held.filter(n => !names.includes(n)).length;
      const cost = changed / E.K * E.SIDE; // fracción rotada × costo por lado
      const gross = pick.length ? pick.reduce((x, r) => x + r[2], 0) / pick.length : 0;
      weeks.push({ t: mon * D, ret: gross - cost, ew, names }); held = names;
    }
    return weeks;
  };
  function rng(seed) { let x = seed >>> 0; return () => { x ^= x << 13; x >>>= 0; x ^= x >> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }
  E.stats = function (w) {
    const r = w.map(x => x.ret), n = r.length; if (!n) return { n: 0 };
    const mu = r.reduce((a, b) => a + b, 0) / n, sd = Math.sqrt(r.reduce((a, b) => a + (b - mu) ** 2, 0) / (n - 1));
    let eq = 1, pk = 1, dd = 0; for (const x of r) { eq *= 1 + x; pk = Math.max(pk, eq); dd = Math.max(dd, 1 - eq / pk); }
    let eqb = 1; for (const x of w) eqb *= 1 + x.ew;
    const R = rng(20), B = 2000, blk = 4; let le = 0;
    for (let b = 0; b < B; b++) { let s = 0, c = 0; while (c < n) { const st = Math.floor(R() * n); for (let j = 0; j < blk && c < n; j++, c++) s += r[(st + j) % n]; } if (s / n <= 0) le++; }
    const ex = w.reduce((a, x) => a + x.ret - x.ew, 0) / n;
    return { n, mu: +(mu * 100).toFixed(2), pos: +(r.filter(x => x > 0).length / n * 100).toFixed(1), sharpe: +(mu / sd * Math.sqrt(52)).toFixed(2),
      dd: +(dd * 100).toFixed(1), cum: +((eq - 1) * 100).toFixed(0), bench: +((eqb - 1) * 100).toFixed(0), ex: +(ex * 100).toFixed(2), p: +((le + 1) / (B + 1)).toFixed(4) };
  };
  function bh(ps, q) { const o = ps.map((p, i) => [p, i]).sort((a, b) => a[0] - b[0]); const m = ps.length; let kmax = -1; o.forEach(([p], k) => { if (p <= q * (k + 1) / m) kmax = k; }); const pass = new Array(m).fill(false); for (let k = 0; k <= kmax; k++) pass[o[k][1]] = true; return pass; }
  E.CANDS = { M7: [7, false], M28: [28, false], M7F: [7, true], M28F: [28, true] };
  E.dev = function () {
    E.weeks = {}; const res = {};
    for (const c in E.CANDS) { E.weeks[c] = E.run(...E.CANDS[c]); res[c] = E.stats(E.weeks[c].filter(x => x.t >= E.DEV_FROM && x.t < E.DEV_END)); }
    const names = Object.keys(res), pass = bh(names.map(c => res[c].p), 0.05);
    names.forEach((c, i) => { res[c].pass = pass[i] && res[c].mu > 0 && res[c].dd < 60; });
    return res;
  };
  E.unseal = function (cands) {
    E.access.push({ at: new Date().toISOString(), cands }); const o = {};
    for (const c of cands) { const r = E.stats(E.weeks[c].filter(x => x.t >= E.DEV_END)); r.pass = r.mu > 0 && r.p < 0.05 / cands.length && r.dd < 60; o[c] = r; }
    return o;
  };
  G.E20 = E;
})(typeof window !== 'undefined' ? window : globalThis);

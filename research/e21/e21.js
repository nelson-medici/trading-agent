// E21 — análisis. Preregistro: engine/docs/prereg-e21-futuros-perpetuos-20261209.md (commit 3127b9a)
// Requiere window.E21.data cargado por e21_load.js. Periodo 'dev' o 'hold' (holdout: se abre una vez, queda en E21.access).
(function (G) {
  const E = G.E21, D = 864e5, H8 = 8 * 3600e3;
  E.DEV_FROM = Date.UTC(2021, 0, 1); E.DEV_END = Date.UTC(2024, 6, 1); E.A_FROM = Date.UTC(2022, 0, 1);
  E.SIDE = 0.0007; E.RT = 0.0014; E.access = E.access || [];
  const inP = (t, per) => per === 'dev' ? (t >= E.DEV_FROM && t < E.DEV_END) : (t >= E.DEV_END && t < E.END);
  function guard(per, what) { if (per === 'hold') { E.access.push({ ts: new Date().toISOString(), what }); } }
  function rng(seed) { let x = seed >>> 0; return () => { x ^= x << 13; x >>>= 0; x ^= x >> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }
  E.bh = function (ps, q) { const o = ps.map((p, i) => [p, i]).sort((a, b) => a[0] - b[0]); const m = ps.length; let kmax = -1; o.forEach(([p], k) => { if (p <= q * (k + 1) / m) kmax = k; }); const pass = new Array(m).fill(false); for (let k = 0; k <= kmax; k++) pass[o[k][1]] = true; return pass; };
  function wilson(k, n) { if (!n) return [0, 0]; const z = 1.96, p = k / n, d = 1 + z * z / n, c = p + z * z / (2 * n), h = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)); return [+((c - h) / d * 100).toFixed(1), +((c + h) / d * 100).toFixed(1)]; }
  // funding: suma de tasas con fundingTime en (a, b]
  function fundSum(f, a, b) { let s = 0; for (let i = lb(f, a + 1); i < f.length && f[i][0] <= b + 60000; i++) if (f[i][0] > a + 60000) s += f[i][1]; return s; }
  function lb(f, t) { let lo = 0, hi = f.length; while (lo < hi) { const m = (lo + hi) >> 1; if (f[m][0] < t - 120000) lo = m + 1; else hi = m; } return lo; }
  // bootstrap por bloques de 7 días sobre una serie [{t, v}] de la media <= 0
  function bootMean(rows, B, seed) {
    const blocks = new Map(); for (const r of rows) { const k = Math.floor(r.t / (7 * D)); if (!blocks.has(k)) blocks.set(k, []); blocks.get(k).push(r.v); }
    const bl = [...blocks.values()], nb = bl.length, R = rng(seed); let le = 0;
    for (let b = 0; b < B; b++) { let s = 0, c = 0; for (let j = 0; j < nb; j++) { const x = bl[Math.floor(R() * nb)]; for (const v of x) { s += v; c++; } } if (s / c <= 0) le++; }
    return (le + 1) / (B + 1);
  }
  E.bootMean = bootMean;
  function tradeStats(tr) {
    const n = tr.length; if (!n) return { n: 0 };
    const w = tr.filter(x => x > 0), l = tr.filter(x => x <= 0), sw = w.reduce((a, b) => a + b, 0), sl = -l.reduce((a, b) => a + b, 0);
    return { n, win: +(w.length / n * 100).toFixed(1), ci: wilson(w.length, n), avgW: +(w.length ? sw / w.length * 100 : 0).toFixed(2), avgL: +(l.length ? -sl / l.length * 100 : 0).toFixed(2), ev: +(tr.reduce((a, b) => a + b, 0) / n * 100).toFixed(3), pf: +(sl ? sw / sl : 99).toFixed(2) };
  }
  // ---------------------------------------------------------------- Parte C (diario largo/corto)
  function ema(a, n) { const k = 2 / (n + 1), o = new Array(a.length).fill(NaN); let e = NaN; for (let i = 0; i < a.length; i++) { e = isNaN(e) ? a[i] : a[i] * k + e * (1 - k); if (i >= n - 1) o[i] = e; } return o; }
  function signals(d1, cand) {
    const c = d1.map(x => x[4]), h = d1.map(x => x[2]), l = d1.map(x => x[3]), n = c.length, s = new Array(n).fill(0), e50 = ema(c, 50);
    let st = 0;
    for (let i = 0; i < n; i++) {
      if (i < 50) { s[i] = 0; continue; }
      if (cand === 'C1') s[i] = c[i] / c[i - 20] > 1 ? 1 : -1;
      else if (cand === 'C2') s[i] = c[i] > e50[i] ? 1 : -1;
      else if (cand === 'C3') s[i] = c[i] < e50[i] ? -1 : 0;
      else if (cand === 'C4') {
        let hh20 = -Infinity, ll20 = Infinity, hh10 = -Infinity, ll10 = Infinity;
        for (let k = i - 20; k < i; k++) { hh20 = Math.max(hh20, h[k]); ll20 = Math.min(ll20, l[k]); }
        for (let k = i - 10; k < i; k++) { hh10 = Math.max(hh10, h[k]); ll10 = Math.min(ll10, l[k]); }
        if (st === 1 && c[i] < ll10) st = 0;
        if (st === -1 && c[i] > hh10) st = 0;
        if (st !== 1 && c[i] > hh20) st = 1;
        else if (st !== -1 && c[i] < ll20) st = -1;
        s[i] = st;
      } else if (cand === 'BH') s[i] = 1;
      else if (cand === 'BHS') s[i] = -1;
    }
    return s;
  }
  // devuelve trades [{t, r}] y pnl diario {dayT: frac del nocional}
  function runSym(sym, cand) {
    const { d1, f } = E.data[sym], s = signals(d1, cand), trades = [], daily = new Map();
    let pos = 0, entry = 0, tEntry = 0, acc = 0, liq = false;
    for (let i = 1; i < d1.length; i++) {
      const T = d1[i][0], want = s[i - 1];
      if (want !== pos) {
        if (pos !== 0) { trades.push({ t: tEntry, r: acc - E.SIDE, side: pos }); daily.set(T, (daily.get(T) || 0) - E.SIDE); }
        pos = want; liq = false;
        if (pos !== 0) { entry = d1[i][1]; tEntry = T; acc = -E.SIDE; daily.set(T, (daily.get(T) || 0) - E.SIDE); }
      }
      if (pos !== 0) {
        const o = d1[i][1], c = d1[i][4], prev = i > 0 ? d1[i - 1][4] : o;
        const fs = fundSum(f, T, T + D - 1);
        let pnl = pos * (c - prev) / entry - pos * fs * c / entry;          // trade: nocional fijo a la entrada
        let dv = pos * (c / prev - 1) - pos * fs;                            // portafolio: rebalanceo diario (v2)
        if (pos === -1 && d1[i][2] >= entry * 2) { pnl = -1 - acc; liq = true; }
        if (pos === -1 && d1[i][2] >= prev * 2) dv = -1;
        acc += pnl; daily.set(T, (daily.get(T) || 0) + dv);
        if (liq) { trades.push({ t: tEntry, r: acc, side: pos }); pos = 0; s[i] = 0; }
      }
    }
    return { trades, daily };
  }
  E.partC = function (per, cands) {
    guard(per, 'partC ' + cands.join(','));
    const res = {};
    for (const cand of cands) {
      const allT = [], dayMap = new Map(), y26 = [];
      for (const sym of E.SYMS) {
        const { trades, daily } = runSym(sym, cand);
        for (const t of trades) if (inP(t.t, per)) { allT.push(t.r); if (t.t >= Date.UTC(2026, 0, 1)) y26.push(t.r); }
        for (const [T, v] of daily) if (inP(T, per)) dayMap.set(T, (dayMap.get(T) || 0) + v / E.SYMS.length);
      }
      const days = [...dayMap.entries()].sort((a, b) => a[0] - b[0]).map(([t, v]) => ({ t, v }));
      const mu = days.reduce((a, b) => a + b.v, 0) / days.length, sd = Math.sqrt(days.reduce((a, b) => a + (b.v - mu) ** 2, 0) / (days.length - 1));
      let cum = 0, pk = 0, dd = 0; for (const d of days) { cum += d.v; pk = Math.max(pk, cum); dd = Math.max(dd, pk - cum); }
      res[cand] = Object.assign(tradeStats(allT), { days: days.length, muD: +(mu * 1e4).toFixed(2), sharpe: +(mu / sd * Math.sqrt(365)).toFixed(2), dd: +(dd * 100).toFixed(1), cum: +(cum * 100).toFixed(0), p: +bootMean(days, 2000, 21).toFixed(4), ev26: tradeStats(y26).ev, n26: y26.length });
    }
    return res;
  };
  // ---------------------------------------------------------------- Parte A (funding + basis, logística walk-forward)
  E.buildA = function () {
    const rows = [];
    for (const sym of E.SYMS) {
      const { k8, p8, f } = E.data[sym], pm = new Map(p8.map(x => [x[0], x[4]])), c = k8.map(x => x[4]);
      for (let i = 150; i < k8.length - 2; i++) {
        const t = k8[i][0], fi = lb(f, t + 60000 + 1);
        let fl = [], k = fi; while (k < f.length && f[k][0] <= t + 60000) k++; for (let q = k - 1; q >= 0 && fl.length < 9; q--) fl.push(f[q][1]);
        const b1 = pm.get(k8[i - 1][0]), b2 = pm.get(k8[i - 2][0]), b3 = pm.get(k8[i - 3][0]);
        if (fl.length < 9 || b1 == null || b2 == null || b3 == null) continue;
        let sma = 0; for (let q = i - 150; q < i; q++) sma += c[q]; sma /= 150;
        const base = [c[i - 1] / c[i - 2] - 1, c[i - 1] / c[i - 4] - 1, c[i - 1] / c[i - 10] - 1, c[i - 1] / c[i - 22] - 1, c[i - 1] / sma - 1];
        const fut = [fl[0], fl.reduce((a, b) => a + b, 0) / 9, b1, (b1 + b2 + b3) / 3];
        const y8 = c[i] / c[i - 1] - 1, y24 = c[i + 2] / c[i - 1] - 1;
        rows.push({ sym, t, base, fut, y8, y24, f8: fundSum(f, t, t + H8), f24: fundSum(f, t, t + 3 * H8) });
      }
    }
    rows.sort((a, b) => a.t - b.t); E.rowsA = rows; return rows.length;
  };
  function fitLogit(X, y, lam) {
    const n = X.length, p = X[0].length; const mu = new Array(p).fill(0), sd = new Array(p).fill(0);
    for (const x of X) for (let j = 0; j < p; j++) mu[j] += x[j] / n;
    for (const x of X) for (let j = 0; j < p; j++) sd[j] += (x[j] - mu[j]) ** 2 / n;
    for (let j = 0; j < p; j++) sd[j] = Math.sqrt(sd[j]) || 1;
    const Z = X.map(x => [1, ...x.map((v, j) => (v - mu[j]) / sd[j])]), P = p + 1; let w = new Array(P).fill(0);
    for (let it = 0; it < 25; it++) {
      const g = new Array(P).fill(0), Hm = Array.from({ length: P }, () => new Array(P).fill(0));
      for (let i = 0; i < n; i++) { const z = Z[i]; let e = 0; for (let j = 0; j < P; j++) e += w[j] * z[j]; const pr = 1 / (1 + Math.exp(-e)), r = pr - y[i], v = pr * (1 - pr); for (let j = 0; j < P; j++) { g[j] += r * z[j] / n; for (let k = 0; k <= j; k++) Hm[j][k] += v * z[j] * z[k] / n; } }
      for (let j = 1; j < P; j++) { g[j] += lam * w[j]; Hm[j][j] += lam; }
      for (let j = 0; j < P; j++) for (let k = j + 1; k < P; k++) Hm[j][k] = Hm[k][j];
      const step = solve(Hm, g); let mx = 0; for (let j = 0; j < P; j++) { w[j] -= step[j]; mx = Math.max(mx, Math.abs(step[j])); }
      if (mx < 1e-7) break;
    }
    return x => { let e = w[0]; for (let j = 0; j < p; j++) e += w[j + 1] * (x[j] - mu[j]) / sd[j]; return 1 / (1 + Math.exp(-e)); };
  }
  function solve(A, b) { const n = b.length, M = A.map((r, i) => [...r, b[i]]); for (let i = 0; i < n; i++) { let mx = i; for (let k = i + 1; k < n; k++) if (Math.abs(M[k][i]) > Math.abs(M[mx][i])) mx = k; [M[i], M[mx]] = [M[mx], M[i]]; for (let k = i + 1; k < n; k++) { const fct = M[k][i] / M[i][i]; for (let j = i; j <= n; j++) M[k][j] -= fct * M[i][j]; } } const x = new Array(n).fill(0); for (let i = n - 1; i >= 0; i--) { let s = M[i][n]; for (let j = i + 1; j < n; j++) s -= M[i][j] * x[j]; x[i] = s / M[i][i]; } return x; }
  // walk-forward: devuelve por fila pb (baseline) y pa (aumentado) para horizonte h ('y8'|'y24')
  E.walkA = function (h) {
    const rows = E.rowsA, hor = h === 'y8' ? H8 : 3 * H8, key = h + '_wf';
    for (let R = E.A_FROM; R < E.END; R += 30 * D) {
      const tr = rows.filter(r => r.t + hor <= R - D && r.t >= E.DEV_FROM), te = rows.filter(r => r.t >= R && r.t < R + 30 * D);
      if (!te.length) continue;
      const y = tr.map(r => r[h] > 0 ? 1 : 0);
      const mb = fitLogit(tr.map(r => r.base), y, 1e-3), ma = fitLogit(tr.map(r => [...r.base, ...r.fut]), y, 1e-3);
      for (const r of te) r[key] = [mb(r.base), ma([...r.base, ...r.fut])];
    }
    return rows.filter(r => r[key]).length;
  };
  function wAUC(sorted, wts) { // sorted asc por score: [{s, y, b}], wts por bloque
    let negW = 0, auc = 0, P = 0, N = 0, i = 0;
    while (i < sorted.length) { let j = i, pw = 0, nw = 0; while (j < sorted.length && sorted[j].s === sorted[i].s) { const w = wts.get(sorted[j].b) || 0; if (sorted[j].y) pw += w; else nw += w; j++; } auc += pw * (negW + nw / 2); negW += nw; P += pw; N += nw; i = j; }
    return auc / (P * N);
  }
  E.partA = function (per) {
    guard(per, 'partA');
    const out = {};
    for (const h of ['y8', 'y24']) {
      const key = h + '_wf', rs = E.rowsA.filter(r => r[key] && inP(r.t, per) && r.t >= E.A_FROM);
      const blk = r => Math.floor(r.t / (7 * D)), blocks = [...new Set(rs.map(blk))];
      const sb = rs.map(r => ({ s: r[key][0], y: r[h] > 0 ? 1 : 0, b: blk(r) })).sort((a, b) => a.s - b.s);
      const sa = rs.map(r => ({ s: r[key][1], y: r[h] > 0 ? 1 : 0, b: blk(r) })).sort((a, b) => a.s - b.s);
      const one = new Map(blocks.map(b => [b, 1])), aucB = wAUC(sb, one), aucA = wAUC(sa, one);
      const R = rng(7); let le = 0; const B = 1000;
      for (let k = 0; k < B; k++) { const w = new Map(); for (let q = 0; q < blocks.length; q++) { const b = blocks[Math.floor(R() * blocks.length)]; w.set(b, (w.get(b) || 0) + 1); } if (wAUC(sa, w) - wAUC(sb, w) <= 0) le++; }
      const accB = rs.filter(r => (r[key][0] > 0.5) === (r[h] > 0)).length / rs.length, accA = rs.filter(r => (r[key][1] > 0.5) === (r[h] > 0)).length / rs.length;
      // económica
      let tr = [];
      for (const r of rs) {
        if (h === 'y24' && new Date(r.t).getUTCHours() !== 0) continue;
        const pa = r[key][1]; if (Math.abs(pa - 0.5) < 0.03) continue;
        const side = pa > 0.5 ? 1 : -1; tr.push({ t: r.t, v: side * r[h] - E.RT - side * (h === 'y8' ? r.f8 : r.f24) });
      }
      out[h] = { n: rs.length, aucB: +aucB.toFixed(4), aucA: +aucA.toFixed(4), dAUC: +(aucA - aucB).toFixed(4), pAUC: +((le + 1) / (B + 1)).toFixed(4), accB: +(accB * 100).toFixed(1), accA: +(accA * 100).toFixed(1), trade: Object.assign(tradeStats(tr.map(x => x.v)), { p: tr.length ? +bootMean(tr, 2000, 9).toFixed(4) : 1 }) };
    }
    return out;
  };
})(window);

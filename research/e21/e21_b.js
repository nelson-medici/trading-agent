// E21 parte B (exploratoria): OI, long/short ratio y flujo taker 1h, últimos 30 días. Misma-origen fapi.binance.com.
(function (G) {
  const E = G.E21, H = 3600e3, D = 864e5;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  async function j(u) { for (let k = 0; k < 4; k++) { const r = await fetch(u); if (r.ok) return r.json(); await sleep(1500 * (k + 1)); } throw new Error('fail ' + u); }
  async function hist(path, sym, from, to) { // paginado de a 500 (límite de la API)
    const out = []; let t = from;
    while (t < to) { const a = await j(`${path}?symbol=${sym}USDT&period=1h&limit=500&startTime=${t}&endTime=${Math.min(to, t + 499 * H)}`); if (!a.length) break; out.push(...a); t = a[a.length - 1].timestamp + H; await sleep(150); }
    return out;
  }
  E.loadB = async function () {
    const to = Math.floor(Date.now() / H) * H, from = to - 29 * D; E.B = { from, to, d: {} };
    for (const s of E.SYMS) {
      const oi = await hist('/futures/data/openInterestHist', s, from, to);
      const gl = await hist('/futures/data/globalLongShortAccountRatio', s, from, to);
      const tp = await hist('/futures/data/topLongShortPositionRatio', s, from, to);
      const tk = await hist('/futures/data/takerlongshortRatio', s, from, to);
      const kl = await j(`/fapi/v1/klines?symbol=${s}USDT&interval=1h&startTime=${from}&limit=1000`);
      E.B.d[s] = { oi: new Map(oi.map(x => [x.timestamp, +x.sumOpenInterestValue])), gl: new Map(gl.map(x => [x.timestamp, +x.longShortRatio])),
        tp: new Map(tp.map(x => [x.timestamp, +x.longShortRatio])), tk: new Map(tk.map(x => [x.timestamp, +x.buySellRatio])), op: new Map(kl.map(x => [x[0], +x[1]])) };
    }
    return E.SYMS.map(s => s + ':' + E.B.d[s].oi.size + '/' + E.B.d[s].gl.size + '/' + E.B.d[s].tp.size + '/' + E.B.d[s].tk.size + '/' + E.B.d[s].op.size).join(' ');
  };
  E.FB = ['oi_ch1', 'oi_ch24', 'lsr_global', 'lsr_top', 'taker', 'd24_lsr_global', 'd24_lsr_top', 'd24_taker'];
  // features con timestamp <= t - 1h (una hora de rezago extra por seguridad); objetivo: apertura(t+4h)/apertura(t) - 1
  E.buildB = function () {
    const rows = [];
    for (const s of E.SYMS) {
      const d = E.B.d[s];
      for (let t = E.B.from + 26 * H; t + 4 * H <= E.B.to; t += H) {
        const u = t - H, g = (m, x) => m.get(x);
        const v = [g(d.oi, u) / g(d.oi, u - H) - 1, g(d.oi, u) / g(d.oi, u - 24 * H) - 1, g(d.gl, u), g(d.tp, u), g(d.tk, u),
          g(d.gl, u) - g(d.gl, u - 24 * H), g(d.tp, u) - g(d.tp, u - 24 * H), g(d.tk, u) - g(d.tk, u - 24 * H)];
        const p0 = d.op.get(t), p4 = d.op.get(t + 4 * H);
        if (v.some(x => x == null || !isFinite(x)) || !p0 || !p4) continue;
        rows.push({ s, t, v, y: p4 / p0 - 1 });
      }
    }
    E.rowsB = rows; return rows.length;
  };
  function rank(a) { const o = a.map((v, i) => [v, i]).sort((x, y) => x[0] - y[0]), r = new Array(a.length); let i = 0; while (i < o.length) { let k = i; while (k + 1 < o.length && o[k + 1][0] === o[i][0]) k++; for (let q = i; q <= k; q++) r[o[q][1]] = (i + k) / 2; i = k + 1; } return r; }
  function pear(x, y) { const n = x.length, mx = x.reduce((a, b) => a + b, 0) / n, my = y.reduce((a, b) => a + b, 0) / n; let sxy = 0, sxx = 0, syy = 0; for (let i = 0; i < n; i++) { sxy += (x[i] - mx) * (y[i] - my); sxx += (x[i] - mx) ** 2; syy += (y[i] - my) ** 2; } return sxy / Math.sqrt(sxx * syy); }
  function icAvg(rows, j) { let s = 0, c = 0; for (const sym of E.SYMS) { const r = rows.filter(x => x.s === sym); if (r.length < 30) continue; s += pear(rank(r.map(x => x.v[j])), rank(r.map(x => x.y))); c++; } return s / c; }
  E.partB = function () {
    const rows = E.rowsB, days = [...new Set(rows.map(r => Math.floor(r.t / D)))], byDay = new Map(days.map(d => [d, rows.filter(r => Math.floor(r.t / D) === d)]));
    let x = 7 >>> 0; const R = () => { x ^= x << 13; x >>>= 0; x ^= x >> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; };
    const res = E.FB.map((name, j) => {
      const ic = icAvg(rows, j); let le = 0; const B = 300;
      for (let b = 0; b < B; b++) { const rs = []; for (let q = 0; q < days.length; q++) rs.push(...byDay.get(days[Math.floor(R() * days.length)])); const v = icAvg(rs, j); if (Math.sign(v) !== Math.sign(ic) || v === 0) le++; }
      return { name, ic: +ic.toFixed(4), p2: +Math.min(1, 2 * (le + 1) / (B + 1)).toFixed(4) };
    });
    const pass = E.bh(res.map(r => r.p2), 0.05); res.forEach((r, i) => r.bh = pass[i]);
    return { n: rows.length, days: days.length, res };
  };
})(window);

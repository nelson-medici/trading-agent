// E28/E29/E30 · 2026-12-10 · corre en una pestaña de https://fapi.binance.com (Chrome de Nelson), endpoints públicos.
// Preregistro: knowledge/claude/prereg-e28-e29-bots-funding-grilla-20261210.md
// Carga: E28 = klines 1d + fundingRate de 30 perps desde 2022-06-20; E29/E30 = klines 5m de BTC ETH SOL XRP DOGE.

// ---- E28 factor transversal de funding (semanal, terciles) ----
E28.run = function (lbDays, from, to, cost = 0.0007) {
  const D = 864e5, W = 7 * D, px = {}, fu = {};
  for (const s in E28.data) { const m = new Map(); for (const x of E28.data[s].d) m.set(x[0], x[1]); px[s] = m; fu[s] = E28.data[s].f; }
  const sumF = (s, a, b) => { let t = 0, n = 0; for (const x of fu[s]) if (x[0] >= a && x[0] < b) { t += x[1]; n++; } return [t, n]; };
  let t = from; while (new Date(t).getUTCDay() !== 1) t += D;
  const rets = []; let wOld = {};
  for (; t + W <= to; t += W) {
    const cand = [];
    for (const s in px) { const p0 = px[s].get(t), p1 = px[s].get(t + W); if (!p0 || !p1) continue;
      const [sig, n] = sumF(s, t - lbDays * D, t); if (n < lbDays * 2) continue; const [hf] = sumF(s, t, t + W);
      cand.push({ s, sig, r: p1 / p0 - 1, hf }); }
    if (cand.length < 9) continue; cand.sort((a, b) => a.sig - b.sig); const k = Math.floor(cand.length / 3);
    const L = cand.slice(0, k), S = cand.slice(-k), w = {}; L.forEach(c => w[c.s] = 0.5 / k); S.forEach(c => w[c.s] = -0.5 / k);
    let to_ = 0; new Set([...Object.keys(w), ...Object.keys(wOld)]).forEach(x => to_ += Math.abs((w[x] || 0) - (wOld[x] || 0))); wOld = w;
    const gross = L.reduce((a, c) => a + (c.r - c.hf), 0) * 0.5 / k + S.reduce((a, c) => a + (-c.r + c.hf), 0) * 0.5 / k;
    rets.push({ t, net: gross - cost * to_, gross });
  }
  return rets;
};

// ---- E29 grilla neutral diaria (pos = -ref, ±N unidades, cierre 24h) ----
E29.sim = function (sym, s, N = 5, mk = 0.0002, tk = 0.0007) {
  const bars = E29.data[sym], fmap = new Map(E28.data[sym].f.map(x => [Math.round(x[0] / 3600e3), x[1]])), D = 864e5, days = [];
  let i = 0;
  while (i < bars.length) {
    const day = Math.floor(bars[i][0] / D), P0 = bars[i][1], q = (1 / N) / P0, Lv = k => P0 * Math.pow(1 + s, k);
    let ref = 0, cash = 0, fills = 0, last = null;
    const move = (a, b) => { if (b < a) { while (ref > -N && b < Lv(ref - 1)) { const L = Lv(ref - 1); cash -= q * L * (1 + mk); ref--; fills++; } }
      else { while (ref < N && b > Lv(ref + 1)) { const L = Lv(ref + 1); cash += q * L * (1 - mk); ref++; fills++; } } };
    for (; i < bars.length && Math.floor(bars[i][0] / D) === day; i++) { const [t, o, h, l, c] = bars[i];
      const fr = fmap.get(Math.round(t / 3600e3)); if (fr !== undefined && t % (8 * 3600e3) === 0) cash -= (-ref) * q * o * fr;
      if (c >= o) { move(o, l); move(l, h); move(h, c); } else { move(o, h); move(h, l); move(l, c); } last = c; }
    const pos = -ref; cash += pos * q * last - tk * Math.abs(pos) * q * last; days.push({ ret: cash, fills, pos });
  }
  return { days };
};

// ---- E30 atrapa-mechas: límite a d% bajo/sobre el cierre de hace 1h, salida a mercado tras H horas ----
E30.sim = function (sym, d, Hh, side, cost = 0.0009, data = E29.data) {
  const b = data[sym], H = Hh * 12, tr = []; let busy = -1;
  for (let i = 12; i < b.length - H; i++) { if (i <= busy) continue; const ref = b[i - 12][4];
    if (side > 0) { const L = ref * (1 - d); if (b[i][3] < L && b[i][1] >= L) { tr.push({ t: b[i][0], r: b[i + H][4] / L - 1 - cost }); busy = i + H; } }
    else { const L = ref * (1 + d); if (b[i][2] > L && b[i][1] <= L) { tr.push({ t: b[i][0], r: L / b[i + H][4] - 1 - cost }); busy = i + H; } } }
  return tr;
};
// Estadística: bootstrap unilateral (E28 bloques de 4 semanas, E29 bloques de 5 días, E30 conglomerados por día), BH q 0,05.

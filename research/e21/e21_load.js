// E21 — carga de datos públicos de futuros (misma-origen en https://fapi.binance.com, sin claves).
// Preregistro: engine/docs/prereg-e21-futuros-perpetuos-20261209.md (commit 3127b9a)
(function (G) {
  const E = G.E21 = G.E21 || {};
  E.SYMS = ['BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'DOGE', 'ADA', 'LINK', 'AVAX', 'LTC'];
  E.FROM = Date.UTC(2020, 8, 1); E.END = Date.UTC(2026, 11, 8);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  async function j(u) { for (let k = 0; k < 4; k++) { const r = await fetch(u); if (r.ok) return r.json(); await sleep(1500 * (k + 1)); } throw new Error('fail ' + u); }
  async function kl(path, sym, iv, ms) {
    const out = []; let t = E.FROM;
    while (t < E.END) {
      const a = await j(`${path}?symbol=${sym}USDT&interval=${iv}&startTime=${t}&limit=1500`);
      if (!a.length) break;
      for (const x of a) if (x[0] < E.END) out.push([x[0], +x[1], +x[2], +x[3], +x[4]]);
      const nt = a[a.length - 1][0] + ms; if (nt <= t) break; t = nt; await sleep(120);
    }
    return out;
  }
  async function fund(sym) {
    const out = []; let t = E.FROM;
    while (t < E.END) {
      const a = await j(`/fapi/v1/fundingRate?symbol=${sym}USDT&startTime=${t}&limit=1000`);
      if (!a.length) break;
      for (const x of a) if (x.fundingTime < E.END) out.push([x.fundingTime, +x.fundingRate]);
      const nt = a[a.length - 1].fundingTime + 1; if (nt <= t || a.length < 1000) break; t = nt; await sleep(120);
    }
    return out;
  }
  E.load = async function () {
    E.data = E.data || {}; const H8 = 8 * 3600e3, D = 864e5;
    for (const s of E.SYMS) {
      if (E.data[s]) continue;
      const k8 = await kl('/fapi/v1/klines', s, '8h', H8);
      const p8 = await kl('/fapi/v1/premiumIndexKlines', s, '8h', H8);
      const d1 = await kl('/fapi/v1/klines', s, '1d', D);
      const f = await fund(s);
      E.data[s] = { k8, p8, d1, f };
    }
    return E.SYMS.map(s => `${s}:${E.data[s].k8.length}/${E.data[s].p8.length}/${E.data[s].d1.length}/${E.data[s].f.length} ${new Date(E.data[s].k8[0][0]).toISOString().slice(0, 10)}`).join(' ');
  };
})(window);

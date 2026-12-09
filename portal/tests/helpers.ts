export interface C { time: number; open: number; high: number; low: number; close: number; volume: number }

/** Caminata aleatoria determinística (sin deriva): no hay nada que predecir. */
export function synth(n: number, seed: number, vol = 0.004, t0 = 1609459200, step = 3600): C[] {
  let s = seed >>> 0;
  const R = () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
  const g = () => { let u = 0; for (let i = 0; i < 6; i++) u += R(); return (u - 3) / 0.707; };
  const out: C[] = [];
  let p = 100;
  for (let i = 0; i < n; i++) {
    const o = p; let h = o, l = o, c = o;
    for (let k = 0; k < 4; k++) { c *= Math.exp(g() * vol); h = Math.max(h, c); l = Math.min(l, c); }
    p = c;
    out.push({ time: t0 + i * step, open: o, high: h, low: l, close: c, volume: 100 + R() * 100 });
  }
  return out;
}

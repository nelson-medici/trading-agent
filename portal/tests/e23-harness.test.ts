/**
 * Arnés de medición E23 (research/e23): sin look-ahead, costo aplicado, bootstrap y BH correctos.
 * Si el instrumento mide mal, todo lo que el portal muestra como "medido" está mal.
 */
import { describe, it, expect, beforeEach } from "vitest";
import E from "../../research/e23/e23";
import { synth } from "./helpers";

function reset() { E.trades = []; E.misc = {}; E._sum = undefined; }

describe("E23 arnés", () => {
  beforeEach(reset);

  it("no mira adelante: cambiar las velas posteriores no altera los trades ya cerrados", () => {
    const cs = synth(1400, 9);
    const K = 1000;
    E.runSeries("AAA", "1h", cs, 0, Infinity);
    const before = E.trades.filter((t: any) => t.t <= (cs[K - E.HP - 2].time) * 1000).map((t: any) => `${t.u}|${t.t}|${t.r.toFixed(10)}`);
    reset();
    const alt = cs.map((c, i) => (i <= K ? c : { ...c, open: c.open * 2, high: c.high * 2, low: c.low * 2, close: c.close * 2 }));
    E.runSeries("AAA", "1h", alt, 0, Infinity);
    const after = E.trades.filter((t: any) => t.t <= (cs[K - E.HP - 2].time) * 1000).map((t: any) => `${t.u}|${t.t}|${t.r.toFixed(10)}`);
    expect(before.length).toBeGreaterThan(100);
    expect(after).toEqual(before);
  });

  it("respeta la partición: ninguna entrada fuera de [tFrom, tTo)", () => {
    const cs = synth(1500, 4);
    const tFrom = cs[800].time * 1000, tTo = cs[1200].time * 1000;
    E.runSeries("AAA", "1h", cs, tFrom, tTo);
    expect(E.trades.length).toBeGreaterThan(20);
    for (const t of E.trades) { expect(t.t).toBeGreaterThanOrEqual(tFrom); expect(t.t).toBeLessThan(tTo); }
  });

  it("en una caminata aleatoria el EV bruto es ~0: el neto queda cerca de −costo", () => {
    for (const seed of [1, 2, 3]) E.runSeries("S" + seed, "1h", synth(6000, seed), 0, Infinity);
    const velas = E.trades.filter((t: any) => t.u.startsWith("V:"));
    expect(velas.length).toBeGreaterThan(3000);
    const ev = velas.reduce((s: number, t: any) => s + t.r, 0) / velas.length;
    expect(ev).toBeLessThan(0);
    expect(Math.abs(ev + E.COST)).toBeLessThan(0.0025);
  });

  it("un patrón con stop y target nunca rinde fuera de esos límites (salvo salida por tiempo)", () => {
    E.runSeries("AAA", "1h", synth(6000, 12), 0, Infinity);
    const pats = E.trades.filter((t: any) => t.u.startsWith("P:"));
    expect(pats.length).toBeGreaterThan(50);
    for (const t of pats) { expect(["stop", "target", "time"]).toContain(t.x); if (t.x === "stop") expect(t.r).toBeLessThan(0); if (t.x === "target") expect(t.r).toBeGreaterThan(-E.COST); }
  });

  it("agg4h arma bloques UTC completos", () => {
    const h1 = synth(403, 2);
    const h4 = E.agg4h(h1);
    expect(h4.length).toBe(100);
    const first = h1.slice(0, 4);
    expect(h4[0].open).toBe(first[0].open);
    expect(h4[0].close).toBe(first[3].close);
    expect(h4[0].high).toBe(Math.max(...first.map((c) => c.high)));
    expect(h4[0].volume).toBeCloseTo(first.reduce((s, c) => s + c.volume, 0), 9);
  });

  it("pBoot: p chico con ventaja real, p grande sin ella", () => {
    const ts = Array.from({ length: 400 }, (_, i) => i * 864e5);
    const good = ts.map((_, i) => 0.01 + (i % 2 ? 0.02 : -0.015));
    const bad = ts.map((_, i) => -0.01 + (i % 2 ? 0.02 : -0.015));
    expect(E.pBoot(ts, good)).toBeLessThan(0.01);
    expect(E.pBoot(ts, bad)).toBeGreaterThan(0.99);
  });

  it("summary aplica BH solo sobre unidades con n >= MIN_N y exige EV > 0 y PF > 1", () => {
    const mk = (u: string, n: number, r: (i: number) => number) => { for (let i = 0; i < n; i++) E.trades.push({ u, tf: "1h", sym: "A", t: i * 864e5, r: r(i) }); };
    mk("V:Bueno:bullish", 300, (i) => (i % 2 ? 0.03 : -0.01));
    mk("V:Malo:bullish", 300, (i) => (i % 2 ? 0.01 : -0.03));
    mk("V:Chico:bullish", 50, () => 0.05);
    const s = E.summary();
    expect(s.nTests).toBe(2);
    expect(s.passed).toEqual(["V:Bueno:bullish"]);
    expect(s.rows.find((r: any) => r.u === "V:Chico:bullish").bh).toBeUndefined();
  });
});

/**
 * Arnés de medición E24 (research/e24): sin velas futuras, escenarios bien resueltos, Spearman y bootstrap correctos,
 * y el holdout no se puede descargar.
 */
import { describe, it, expect } from "vitest";
import E from "../../research/e24/e24";
import { analyzeMarket } from "../lib/analyzer";
import { synth } from "./helpers";

const cs = synth(1400, 7);
const higher = { "1d": Array.from({ length: 300 }, (_, i) => ({ close: 100 + i * 0.1, closeMs: (cs[0].time + i * 14400) * 1000 })) };

describe("E24 arnés", () => {
  it("no usa velas futuras: lo posterior a la vela evaluada no cambia motivos ni lectura; solo cambia el resultado", () => {
    const i = 700;
    const a = E.evalAt("X", "1h", cs, i, higher)!;
    const fut = cs.map((c, k) => (k > i ? { ...c, open: c.open * 2, high: c.high * 2, low: c.low * 2, close: c.close * 2 } : c));
    const b = E.evalAt("X", "1h", fut, i, higher)!;
    expect(b.m).toEqual(a.m);
    expect(b.lean).toBe(a.lean);
    expect(b.h4.map((x: number[]) => x[0])).toEqual(a.h4.map((x: number[]) => x[0]));
    expect(b.h5.map((x: number[]) => x[0])).toEqual(a.h5.map((x: number[]) => x[0]));
    // El retorno de referencia va de la apertura de i+1 al cierre de i+20.
    expect(a.r).toBeCloseTo(cs[i + 20].close / cs[i + 1].open - 1, 12);
    // Las velas mayores que cierran después de la vela evaluada no entran.
    const late = { "1d": [...higher["1d"], { close: 1e9, closeMs: (cs[i].time + 3600) * 1000 + 1 }] };
    expect(E.evalAt("X", "1h", cs, i, late)!.m).toEqual(E.evalAt("X", "1h", cs, i, { "1d": higher["1d"].filter((h) => h.closeMs <= (cs[i].time + 3600) * 1000) })!.m);
  });

  it("no evalúa sin ventana completa ni sin las 20 velas de resultado", () => {
    expect(E.evalAt("X", "1h", cs, 498, higher)).toBeNull();
    expect(E.evalAt("X", "1h", cs, cs.length - 20, higher)).toBeNull();
    expect(E.evalAt("X", "1h", cs, cs.length - 21, higher)).not.toBeNull();
  });

  it("todos los motivos del análisis quedan asignados a una de las 12 unidades", () => {
    for (let i = 600; i < 1300; i += 50) {
      const a = analyzeMarket(cs.slice(i - 499, i + 1) as any, "X/USDT", "1h", [{ timeframe: "1d", candles: higher["1d"] }]);
      const known = ["Tendencia en 1 hora", "Tendencia en diario", "Tendencia en semanal", "Tendencia en mensual", "Últimas ", "Estructura:",
        "El precio cerró por", "Divergencia", "Volumen:", "El precio está por", "Patrones activos", "Línea de"];
      for (const r of a.outlook.reasons) expect(known.some((p) => r.text.startsWith(p))).toBe(true);
      const m = E.motiveSigns(a.outlook.reasons, "1h");
      expect(m.length).toBe(12);
      expect(m[0]).toBe(a.outlook.reasons[0].dir);
    }
    const two = [{ text: "Línea de soporte (2 toques): rota hacia abajo", dir: -1 }, { text: "Línea de resistencia (3 toques): rota hacia arriba", dir: 1 }];
    expect(E.motiveSigns(two, "1h")[11]).toBe(0);
    expect(E.motiveSigns([two[0], { text: "Línea de resistencia (2 toques): el precio la respeta", dir: 0 }], "1h")[11]).toBe(-1);
  });

  it("escenario: activa con un cierre más allá del disparador, entra a la apertura siguiente y resuelve objetivo, stop, empate y tiempo", () => {
    const bar = (o: number, h: number, l: number, c: number) => ({ time: 0, open: o, high: h, low: l, close: c, volume: 1 });
    const flat = (n: number, p = 100) => Array.from({ length: n }, () => bar(p, p, p, p));
    const cost = E.COST;
    // disparador 101, objetivo 105, ATR 1 → stop 100
    const mk = (after: any[]) => [bar(100, 100, 100, 100), bar(100, 102, 100, 102), ...after, ...flat(30, 103)];
    expect(E.scenarioTrade(mk([bar(102, 106, 101.5, 105)]), 0, true, 101, 105, 1)).toBeCloseTo(105 / 102 - 1 - cost, 12);
    expect(E.scenarioTrade(mk([bar(102, 103, 99, 100)]), 0, true, 101, 105, 1)).toBeCloseTo(100 / 102 - 1 - cost, 12);
    expect(E.scenarioTrade(mk([bar(102, 106, 99, 104)]), 0, true, 101, 105, 1)).toBeCloseTo(100 / 102 - 1 - cost, 12);
    expect(E.scenarioTrade(mk([bar(102, 103, 101, 102)]), 0, true, 101, 105, 1)).toBeCloseTo(103 / 102 - 1 - cost, 12);
    // nunca cierra más allá del disparador: no hay operación
    expect(E.scenarioTrade([bar(100, 100, 100, 100), ...flat(60)], 0, true, 101, 105, 1)).toBeNull();
    // faltan velas para resolver
    expect(E.scenarioTrade([bar(100, 100, 100, 100), bar(100, 102, 100, 102), ...flat(10)], 0, true, 101, 105, 1)).toBeNull();
    // bajista, espejo: disparador 99, objetivo 95, stop 100
    const dn = [bar(100, 100, 100, 100), bar(100, 100, 98, 98), bar(98, 98.5, 94, 95), ...flat(30, 97)];
    expect(E.scenarioTrade(dn, 0, false, 99, 95, 1)).toBeCloseTo(1 - 95 / 98 - cost, 12);
  });

  it("Spearman ponderado: coincide con el caso conocido y un peso 2 equivale a repetir la observación", () => {
    const ord = (v: number[]) => v.map((_, i) => i).sort((a, b) => v[a] - v[b]);
    const x = [1, 2, 3, 4, 5], y = [5, 6, 7, 8, 7];
    expect(E.spearmanW(x, y, [1, 1, 1, 1, 1], ord(x), ord(y))).toBeCloseTo(0.8208, 3);
    const x2 = [1, 2, 3, 4, 5, 3], y2 = [5, 6, 7, 8, 7, 7];
    expect(E.spearmanW(x, y, [1, 1, 2, 1, 1], ord(x), ord(y))).toBeCloseTo(E.spearmanW(x2, y2, [1, 1, 1, 1, 1, 1], ord(x2), ord(y2)), 12);
    expect(E.spearmanW([1, 1, 1], [1, 2, 3], [1, 1, 1], [0, 1, 2], [0, 1, 2])).toBe(0);
  });

  it("bootstrap por día: efecto real da p chica, sin efecto da p alrededor de 0,5", () => {
    let s = 5; const R = () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
    const days = Array.from({ length: 600 }, (_, i) => Math.floor(i / 3));
    const noise = days.map(() => R() - 0.5);
    const mean = (v: number[]) => (w: number[]) => { let a = 0, b = 0; for (let i = 0; i < v.length; i++) { a += w[i] * v[i]; b += w[i]; } return b ? a / b : 0; };
    expect(E.bootP(days, mean(noise.map((v) => v + 0.2)))).toBeLessThan(0.01);
    const p0 = E.bootP(days, mean(noise.map((v) => v - noise.reduce((a, b) => a + b, 0) / noise.length)));
    expect(p0).toBeGreaterThan(0.3); expect(p0).toBeLessThan(0.7);
  });

  it("en una caminata aleatoria ninguna de las 16 pruebas pasa la corrección, y hay 16 pruebas", () => {
    E.recs = [];
    const save = [E.DEV_FROM, E.DEV_END];
    E.DEV_FROM = 0; E.DEV_END = Number.MAX_SAFE_INTEGER;
    for (const seed of [3, 9, 15]) E.runSeries("X" + seed, "1h", synth(4000, seed), {});
    [E.DEV_FROM, E.DEV_END] = save;
    expect(E.recs.length).toBeGreaterThan(400);
    for (let k = 1; k < E.recs.length; k++) if (E.recs[k].sym === E.recs[k - 1].sym) expect(E.recs[k].t - E.recs[k - 1].t).toBe(20 * 3600);
    const s = E.tests(E.recs);
    expect(s.rows.length).toBe(16);
    expect(s.rows.filter((r: any) => r.bh).length).toBe(0);
  }, 120000);

  it("el holdout no se puede descargar", async () => {
    await expect(E.fetchKlines("BTC", "1h", E.DEV_FROM, E.DEV_END + 1)).rejects.toThrow(/holdout sellado/);
  });
});

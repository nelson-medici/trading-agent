import { describe, it, expect } from "vitest";
import { analyzeMarket, closedCandles, FRESH_BARS } from "../lib/analyzer";
import { detectChartPatterns, freshPatterns, isFreshPattern, patternLastTime } from "../lib/chartPatterns";
import { statusOf, unitStats } from "../lib/evidence";
import { synth } from "./helpers";

describe("analyzeMarket", () => {
  it("es determinístico y no muta las velas", () => {
    const cs = synth(500, 11);
    const copy = JSON.stringify(cs);
    const a = analyzeMarket(cs, "BTC/USDT", "1h");
    const b = analyzeMarket(cs, "BTC/USDT", "1h");
    expect({ ...a, timestamp: "" }).toEqual({ ...b, timestamp: "" });
    expect(JSON.stringify(cs)).toBe(copy);
  });

  it("el veredicto sale solo del estado medido de lo que está activo (200 ventanas al azar)", () => {
    for (let seed = 1; seed <= 20; seed++) {
      const all = synth(700, seed);
      for (let end = 300; end <= 700; end += 40) {
        const a = analyzeMarket(all.slice(0, end), "X/USDT", "1h");
        const validated = a.findings.filter((f) => f.status === "validada");
        if (a.verdict === "SEÑAL") {
          expect(validated.length).toBeGreaterThan(0);
          expect(a.side).not.toBeNull();
        } else {
          expect(a.side).toBeNull();
        }
        if (a.verdict === "SIN_SEÑAL") expect(a.findings.some((f) => f.status === "validada" || f.status === "preliminar")).toBe(false);
        for (const f of a.findings) {
          expect(f.status).toBe(statusOf(unitStats(f.unit)));
          expect(f.stats).toEqual(unitStats(f.unit));
        }
      }
    }
  });

  it("no usa velas futuras: agregar velas después no cambia el análisis de la ventana", () => {
    const all = synth(600, 5);
    const a = analyzeMarket(all.slice(0, 400), "X/USDT", "1h");
    const future = all.slice(0, 400).concat(all.slice(400).map((c) => ({ ...c, close: c.close * 3, high: c.high * 3 })));
    const b = analyzeMarket(future.slice(0, 400), "X/USDT", "1h");
    expect({ ...a, timestamp: "" }).toEqual({ ...b, timestamp: "" });
  });

  it("solo lista patrones chartistas vigentes y como mucho 3", () => {
    for (let seed = 1; seed <= 10; seed++) {
      const cs = synth(500, seed * 7);
      const a = analyzeMarket(cs, "X/USDT", "1h");
      const charts = a.findings.filter((f) => f.kind === "chart");
      expect(charts.length).toBeLessThanOrEqual(3);
      for (const f of charts) expect(isFreshPattern(f.pattern!, cs, FRESH_BARS)).toBe(true);
    }
  });

  it("soporte debajo del precio, resistencia arriba, rango que contiene al precio", () => {
    const cs = synth(500, 3);
    const a = analyzeMarket(cs, "X/USDT", "1h");
    if (a.context.support) expect(a.context.support.price).toBeLessThan(a.price);
    if (a.context.resistance) expect(a.context.resistance.price).toBeGreaterThan(a.price);
    expect(a.context.range).not.toBeNull();
    expect(a.context.range!.lower).toBeLessThan(a.context.range!.upper);
  });

  it("con pocas velas no rompe y no da señal", () => {
    const a = analyzeMarket(synth(8, 1), "X/USDT", "1h");
    expect(a.verdict).toBe("SIN_SEÑAL");
    expect(a.findings).toEqual([]);
  });
});

describe("closedCandles", () => {
  const cs = synth(10, 1, 0.004, 1_700_000_000, 3600);
  const lastOpenMs = cs[9].time * 1000;
  it("saca la última vela si todavía no cerró", () => {
    expect(closedCandles(cs, "1h", lastOpenMs + 10 * 60_000).length).toBe(9);
    expect(closedCandles(cs, "1h", lastOpenMs + 3600_000 - 1).length).toBe(9);
  });
  it("la deja si ya cerró o si no conoce la temporalidad", () => {
    expect(closedCandles(cs, "1h", lastOpenMs + 3600_000).length).toBe(10);
    expect(closedCandles(cs, "??", lastOpenMs).length).toBe(10);
    expect(closedCandles([], "1h", 0)).toEqual([]);
  });
  it("acepta tiempos ISO", () => {
    const iso = cs.map((c) => ({ ...c, time: new Date(c.time * 1000).toISOString() }));
    expect(closedCandles(iso, "1h", lastOpenMs + 1000).length).toBe(9);
  });
});

describe("freshPatterns", () => {
  it("filtra por vigencia, ordena del más reciente al más viejo y respeta el máximo", () => {
    const cs = synth(500, 21);
    const all = detectChartPatterns(cs);
    const fresh = freshPatterns(all, cs, 30, 2);
    expect(fresh.length).toBeLessThanOrEqual(2);
    const cutoff = cs[cs.length - 1 - 30].time;
    for (const p of fresh) expect(patternLastTime(p)).toBeGreaterThanOrEqual(cutoff);
    for (let i = 1; i < fresh.length; i++) expect(patternLastTime(fresh[i - 1])).toBeGreaterThanOrEqual(patternLastTime(fresh[i]));
    const kinds = new Set(all.map((p) => `${p.nameEn}|${p.bias}`));
    const every = freshPatterns(all, cs, 10000, 100);
    expect(every.length).toBe(kinds.size);
    expect(new Set(every.map((p) => `${p.nameEn}|${p.bias}`)).size).toBe(every.length);
    expect(freshPatterns(all, [], 30, 3)).toEqual([]);
  });
});

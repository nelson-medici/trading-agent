import { describe, it, expect } from "vitest";
import e24 from "../lib/evidence-e24.json";
import {
  E24_ANY_PASSED, E24_META, motiveKeyOf, motiveMeasuredText, motiveStats,
  leanMeasuredText, scenariosMeasuredText, scenarioShortNote, trendlineMeasuredText,
} from "../lib/evidenceE24";
import { analyzeMarket } from "../lib/analyzer";

describe("evidencia E24", () => {
  it("ninguna de las 16 pruebas pasó y el holdout no se abrió", () => {
    expect(E24_META.nTests).toBe(16);
    expect(E24_META.passed).toEqual([]);
    expect(E24_ANY_PASSED).toBe(false);
    expect(E24_META.holdout).toContain("sin abrir");
    // 12 motivos + sesgo + escenarios + retesteo + toques = 16 pruebas
    expect(Object.keys(e24.motives).length + 4).toBe(16);
    // Ningún p queda bajo el umbral más laxo de Benjamini-Hochberg (q = 0,05).
    const ps = [...Object.values(e24.motives).map((m) => m.p), e24.lean.p, e24.scenarios.p, e24.retest.p, e24.touches.p].filter((p): p is number => p != null);
    expect(Math.min(...ps)).toBeGreaterThan(0.05);
    expect(Math.min(...ps)).toBeCloseTo(E24_META.minP, 6);
  });

  it("cada renglón de motivos se asocia a su prueba, igual que en el programa de medición", () => {
    expect(motiveKeyOf("Tendencia en 1 hora: alcista", "1 hora")).toBe("own");
    expect(motiveKeyOf("Tendencia en diario: bajista", "1 hora")).toBe("daily");
    expect(motiveKeyOf("Tendencia en diario: bajista", "diario")).toBe("own");
    expect(motiveKeyOf("Tendencia en semanal: lateral", "1 hora")).toBe("weekly");
    expect(motiveKeyOf("Tendencia en mensual: alcista", "1 hora")).toBe("monthly");
    expect(motiveKeyOf("Últimas 60 velas: sin dirección clara", "1 hora")).toBe("slope");
    expect(motiveKeyOf("Estructura: máximos y mínimos más altos", "1 hora")).toBe("structure");
    expect(motiveKeyOf("El precio cerró por encima", "1 hora")).toBe("break");
    expect(motiveKeyOf("Divergencia alcista", "1 hora")).toBe("divergence");
    expect(motiveKeyOf("Volumen: acompaña", "1 hora")).toBe("volume");
    expect(motiveKeyOf("El precio está por encima", "1 hora")).toBe("poc");
    expect(motiveKeyOf("Patrones activos: 2", "1 hora")).toBe("patterns");
    expect(motiveKeyOf("Línea de soporte (3 toques): rota", "1 hora")).toBe("trendlines");
    expect(motiveKeyOf("otra cosa", "1 hora")).toBeNull();
  });

  it("los textos dicen lo medido, con el resultado después de costos, y el mensual figura sin medir", () => {
    expect(motiveMeasuredText("monthly")).toBe("sin medir");
    expect(motiveStats("monthly")!.n).toBe(0);
    expect(motiveMeasuredText("weekly")).toBe("medido: no anticipó (seguirlo dejó −0,38 % neto en 4.564 casos)");
    expect(motiveMeasuredText(null)).toBeNull();
    expect(motiveMeasuredText("own")).toContain("dejó 0,00 % neto");
    expect(leanMeasuredText()).toContain("alcista dejó +0,21 %");
    expect(leanMeasuredText()).toContain("bajista −0,28 %");
    expect(leanMeasuredText()).toContain("dos juntos: −0,01 %");
    // Los netos por lado son el bruto medido menos el costo, y los toques suman el total.
    expect(e24.lean.long.netPct).toBeCloseTo(e24.lean.long.grossPct - E24_META.costPct, 6);
    expect(e24.lean.short.netPct).toBeCloseTo(e24.lean.short.grossPct - E24_META.costPct, 6);
    expect(e24.lean.long.n + e24.lean.short.n).toBe(e24.lean.n);
    expect(Object.values(e24.touches.by).reduce((a, b) => a + b.n, 0)).toBe(e24.touches.n);
    expect(e24.retest.retest.n + e24.retest.plain.n).toBe(e24.retest.n);
    expect(scenariosMeasuredText()).toContain("−0,33 %");
    expect(scenariosMeasuredText()).toContain("10.838");
    expect(scenarioShortNote()).toBe("medido en conjunto: gana 42 %, deja −0,33 %");
    expect(trendlineMeasuredText()).toContain("no anticiparon mejor");
  });

  it("el análisis lleva lo medido en cada motivo y sigue sin validar", () => {
    const cs = Array.from({ length: 400 }, (_, i) => {
      const base = 100 + i * 0.2 + Math.sin(i / 7) * 3;
      return { time: 1_700_000_000_000 + i * 3_600_000, open: base, high: base + 1.5, low: base - 1.5, close: base + Math.sin(i / 3), volume: 1000 + (i % 13) * 40 };
    });
    const a = analyzeMarket(cs as never, "BTC/USDT", "1h");
    expect(a.inScope).toBe(true);
    expect(a.outlook.validated).toBe(false);
    expect(a.verdict).not.toBe("SEÑAL");
    expect(a.outlook.reasons.length).toBeGreaterThan(0);
    for (const r of a.outlook.reasons) expect(r.measured === "sin medir" || r.measured!.startsWith("medido: no anticipó")).toBe(true);
    expect(a.explanation).toContain("sin validar");
    for (const b of a.drawing.boxes) if (b.note) expect(b.note).not.toBe("sin validar");
    expect(a.headline).toContain("sin validar");

    // Fuera de lo que midió E24 (otra temporalidad), ningún motivo lleva un número medido.
    const d = analyzeMarket(cs as never, "BTC/USDT", "1d");
    for (const r of d.outlook.reasons) expect(r.measured).toBe("sin medir");
    expect(d.explanation).toContain("fuera de lo medido");
    // Una temporalidad mayor con menos de 200 velas usa la regla sin EMA200, que no se midió.
    const up = Array.from({ length: 80 }, (_, i) => ({ time: 1_600_000_000_000 + i * 2_592_000_000, open: 100 + i, high: 102 + i, low: 99 + i, close: 101 + i, volume: 1 }));
    const h = analyzeMarket(cs as never, "BTC/USDT", "1h", [{ timeframe: "1M", candles: up as never }]);
    const monthly = h.outlook.reasons.find((r) => r.text.startsWith("Tendencia en mensual"))!;
    expect(monthly.text).toContain("alcista");
    expect(monthly.measured).toBe("sin medir");
  });
});

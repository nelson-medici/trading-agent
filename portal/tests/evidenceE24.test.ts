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
    expect(leanMeasuredText()).toContain("−0,01 %");
    expect(leanMeasuredText()).toContain("9.709");
    expect(scenariosMeasuredText()).toContain("−0,33 %");
    expect(scenariosMeasuredText()).toContain("10.838");
    expect(scenarioShortNote()).toBe("medido: gana 42 %, deja −0,33 %");
    expect(trendlineMeasuredText()).toContain("no anticiparon mejor");
  });

  it("el análisis lleva lo medido en cada motivo y sigue sin validar", () => {
    const cs = Array.from({ length: 400 }, (_, i) => {
      const base = 100 + i * 0.2 + Math.sin(i / 7) * 3;
      return { time: 1_700_000_000_000 + i * 3_600_000, open: base, high: base + 1.5, low: base - 1.5, close: base + Math.sin(i / 3), volume: 1000 + (i % 13) * 40 };
    });
    const a = analyzeMarket(cs as never, "X/USDT", "1h");
    expect(a.outlook.validated).toBe(false);
    expect(a.verdict).not.toBe("SEÑAL");
    expect(a.outlook.reasons.length).toBeGreaterThan(0);
    for (const r of a.outlook.reasons) expect(r.measured === "sin medir" || r.measured!.startsWith("medido: no anticipó")).toBe(true);
    expect(a.explanation).toContain("sin validar");
    for (const b of a.drawing.boxes) if (b.note) expect(b.note).not.toBe("sin validar");
  });
});

import { describe, it, expect } from "vitest";
import e23 from "../lib/evidence-e23.json";
import {
  statusOf, verdictFrom, unitStats, formatStats, indexLiveStats, formatLive, liveKey, inMeasuredScope, MIN_N, E23_META,
  type UnitStats,
} from "../lib/evidence";

const base: UnitStats = { n: 500, hit: 55, lo: 50, hi: 60, w: 2, l: -1.5, ev: 0.3, pf: 1.4, p: 0.001 };

describe("statusOf: el estado sale solo de la medición", () => {
  it("sin datos = sin_medir", () => expect(statusOf(null)).toBe("sin_medir"));
  it("n chico = insuficiente aunque el EV sea enorme", () =>
    expect(statusOf({ ...base, n: MIN_N - 1, ev: 9, pf: 9, bh: true, holdout: true })).toBe("insuficiente"));
  it("EV positivo sin pasar BH = sin_borde (no alcanza con que dé positivo)", () =>
    expect(statusOf({ ...base, bh: false })).toBe("sin_borde"));
  it("pasa BH pero EV <= 0 o PF <= 1 = sin_borde", () => {
    expect(statusOf({ ...base, bh: true, ev: -0.1 })).toBe("sin_borde");
    expect(statusOf({ ...base, bh: true, pf: 0.99 })).toBe("sin_borde");
  });
  it("pasa desarrollo sin holdout = preliminar; con holdout = validada", () => {
    expect(statusOf({ ...base, bh: true })).toBe("preliminar");
    expect(statusOf({ ...base, bh: true, holdout: true })).toBe("validada");
  });
});

describe("verdictFrom: solo hay señal con ventaja validada", () => {
  it("nada activo = SIN_SEÑAL", () => expect(verdictFrom([])).toEqual({ verdict: "SIN_SEÑAL", side: null }));
  it("patrones sin borde, pocos casos o sin medir nunca dan señal", () => {
    const v = verdictFrom([
      { status: "sin_borde", bias: "bullish" }, { status: "insuficiente", bias: "bullish" }, { status: "sin_medir", bias: "bearish" },
    ]);
    expect(v.verdict).toBe("SIN_SEÑAL");
  });
  it("preliminar = OBSERVAR, nunca SEÑAL", () =>
    expect(verdictFrom([{ status: "preliminar", bias: "bullish" }])).toEqual({ verdict: "OBSERVAR", side: null }));
  it("validada = SEÑAL con el lado del sesgo", () => {
    expect(verdictFrom([{ status: "validada", bias: "bullish" }])).toEqual({ verdict: "SEÑAL", side: "long" });
    expect(verdictFrom([{ status: "validada", bias: "bearish" }, { status: "sin_borde", bias: "bullish" }])).toEqual({ verdict: "SEÑAL", side: "short" });
  });
  it("validadas que se contradicen = OBSERVAR", () =>
    expect(verdictFrom([{ status: "validada", bias: "bullish" }, { status: "validada", bias: "bearish" }]).verdict).toBe("OBSERVAR"));
});

describe("evidence-e23.json: integridad de los números medidos", () => {
  const units = e23.units as Record<string, UnitStats>;
  it("trae unidades y metadatos del experimento", () => {
    expect(Object.keys(units).length).toBeGreaterThan(10);
    expect(E23_META.experiment).toBe("E23");
    expect(E23_META.costPct).toBe(0.25);
    expect(E23_META.nTests).toBeGreaterThan(0);
  });
  it("cada unidad tiene números finitos y coherentes", () => {
    for (const [u, s] of Object.entries(units)) {
      expect(/^(P|V|A|R):/.test(u), u).toBe(true);
      expect(Number.isInteger(s.n) && s.n > 0, u).toBe(true);
      for (const k of ["hit", "lo", "hi", "w", "l", "ev", "p"] as const) expect(Number.isFinite(s[k]), `${u}.${k}`).toBe(true);
      expect(s.lo <= s.hit + 0.05 && s.hit <= s.hi + 0.05, u).toBe(true);
      expect(s.hit >= 0 && s.hit <= 100 && s.p >= 0 && s.p <= 1, u).toBe(true);
      expect(s.w >= 0 && s.l <= 0, u).toBe(true);
      // EV = acierto × ganancia media + (1 − acierto) × pérdida media (tolerancia por redondeo)
      const ev = (s.hit / 100) * s.w + (1 - s.hit / 100) * s.l;
      expect(Math.abs(ev - s.ev), `${u} EV`).toBeLessThan(0.06);
    }
  });
  it("bh coincide con la lista de unidades que pasaron y exige n, EV y PF", () => {
    const passed = new Set(E23_META.passed);
    for (const [u, s] of Object.entries(units)) {
      expect(!!s.bh, u).toBe(passed.has(u));
      if (s.bh) { expect(s.n).toBeGreaterThanOrEqual(MIN_N); expect(s.ev).toBeGreaterThan(0); expect(s.pf).toBeGreaterThan(1); }
    }
    expect(Object.values(units).filter((s) => s.n >= MIN_N).length).toBe(E23_META.nTests);
  });
  it("ninguna unidad figura como validada sin holdout", () => {
    for (const s of Object.values(units)) if (statusOf(s) === "validada") expect(s.holdout).toBe(true);
  });
  it("unitStats devuelve null para lo que no se midió", () => expect(unitStats("P:No existe:bullish")).toBeNull());
});

describe("formato", () => {
  it("formatStats muestra n, acierto con IC, EV con signo y PF", () =>
    expect(formatStats({ ...base, ev: -0.214, pf: 0.83, hit: 38.2, lo: 34.1, hi: 42.6, n: 412 }))
      .toBe("412 casos · acierta 38 % (34–43) · deja −0,21 % por operación · PF 0,83"));
  it("con pocos casos no muestra porcentajes", () => {
    expect(formatStats({ ...base, n: 1, hit: 100, pf: 99 })).toBe("1 caso medido: muy pocos para sacar una conclusión.");
    expect(formatStats({ ...base, n: 66 })).toBe("66 casos medidos: muy pocos para sacar una conclusión.");
  });
  it("inMeasuredScope: solo cripto en 1h y 4h", () => {
    expect(inMeasuredScope("BTC/USDT", "1h")).toBe(true);
    expect(inMeasuredScope("ETH/USDT", "4h")).toBe(true);
    expect(inMeasuredScope("BTC/USDT", "5m")).toBe(false);
    expect(inMeasuredScope("AAPL", "1h")).toBe(false);
  });
  it("indexLiveStats pondera por n al juntar fuentes e ignora filas vacías", () => {
    const idx = indexLiveStats([
      { source: "a", pattern_name: "Doble Techo", bias: "bearish", n: 30, wins: 9, ev_net_pct: -3, profit_factor: 0.1, days: 7 },
      { source: "b", pattern_name: "Doble Techo", bias: "bearish", n: 10, wins: 6, ev_net_pct: 1, profit_factor: 2, days: 3 },
      { source: "b", pattern_name: "X", bias: "bullish", n: 0, wins: 0, ev_net_pct: 0, profit_factor: null, days: 0 },
    ]);
    const l = idx[liveKey("Doble Techo", "bearish")];
    expect(l.n).toBe(40); expect(l.wins).toBe(15); expect(l.evNetPct).toBeCloseTo(-2, 9); expect(l.days).toBe(7);
    expect(idx[liveKey("X", "bullish")]).toBeUndefined();
    expect(formatLive(l)).toBe("En vivo (sombra): 40 avisos en 7 días · acierta 38 % · deja −2,00 %");
  });
});

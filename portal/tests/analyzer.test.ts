import { describe, it, expect } from "vitest";
import { analyzeMarket, closedCandles, trendOf, FRESH_BARS, MAX_CHART_FINDINGS, LEAN_THRESHOLD } from "../lib/analyzer";
import { detectChartPatterns, freshPatterns, isFreshPattern, patternLastTime, listPatterns, patternOutcome, patternPhase, type ChartPattern } from "../lib/chartPatterns";
import { zigzag, majorSwings, zigzagPath, rsiSeries, buildDrawing, readTrendline, readTrendlines, trendlineReasons, analysisSwings, BREAK_MAX_BARS, type Swing } from "../lib/chartAnalysis";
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

  it("solo lista patrones chartistas activos (formándose o recién rotos) y respeta el tope", () => {
    for (let seed = 1; seed <= 10; seed++) {
      const cs = synth(500, seed * 7);
      const a = analyzeMarket(cs, "X/USDT", "1h");
      const charts = a.findings.filter((f) => f.kind === "chart");
      expect(charts.length).toBeLessThanOrEqual(MAX_CHART_FINDINGS);
      for (const f of charts) {
        expect(f.phase).toBe(patternPhase(f.pattern!, cs, FRESH_BARS));
        expect(f.phase).not.toBe("pasado");
      }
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

describe("proyección (outlook)", () => {
  it("la inclinación sale de la suma de motivos y nunca se declara validada", () => {
    for (let seed = 1; seed <= 15; seed++) {
      const a = analyzeMarket(synth(500, seed * 3), "X/USDT", "1h");
      const o = a.outlook;
      expect(o.validated).toBe(false);
      if (o.lean === "alcista") expect(o.score).toBeGreaterThanOrEqual(LEAN_THRESHOLD);
      else if (o.lean === "bajista") expect(o.score).toBeLessThanOrEqual(-LEAN_THRESHOLD);
      else expect(Math.abs(o.score)).toBeLessThan(LEAN_THRESHOLD);
      expect(a.verdict).toBe("SIN_SEÑAL");
      expect(a.headline.startsWith("Proyección")).toBe(true);
    }
  });

  it("tres escenarios: el alcista apunta arriba del precio y el bajista abajo; el base lleva la cobertura medida", () => {
    for (let seed = 1; seed <= 15; seed++) {
      const a = analyzeMarket(synth(500, seed * 5), "X/USDT", "1h");
      const [base, bull, bear] = a.outlook.scenarios;
      expect(base.key).toBe("base");
      expect(base.measuredPct).toBeCloseTo(71.87, 1);
      expect(bull.key).toBe("alcista");
      expect(bear.key).toBe("bajista");
      expect(bull.target!).toBeGreaterThan(a.price);
      expect(bear.target!).toBeLessThan(a.price);
      for (const sc of [bull, bear]) if (sc.measuredPct != null) expect(sc.measuredText).toContain("Medido");
      // El nivel de ruptura queda entre el precio y el objetivo, salvo patrón ya roto (el precio ya lo pasó).
      if (!bull.trigger.includes("se mantiene")) expect(bull.triggerPrice!).toBeLessThan(bull.target!);
      if (!bear.trigger.includes("se mantiene")) expect(bear.triggerPrice!).toBeGreaterThan(bear.target!);
      // En el gráfico, un acierto medido siempre va acompañado de lo que dejó después de costos.
      for (const b of a.drawing.boxes) if (b.note && b.note.includes("acierta")) expect(b.note).toContain("deja");
    }
  });

  it("las temporalidades mayores entran como motivos y pueden cambiar la inclinación", () => {
    const cs = synth(500, 9);
    const up = Array.from({ length: 260 }, (_, i) => ({ close: 100 * Math.exp(0.01 * i) }));
    const down = Array.from({ length: 260 }, (_, i) => ({ close: 100 * Math.exp(-0.01 * i) }));
    const a0 = analyzeMarket(cs, "X/USDT", "1h");
    const aUp = analyzeMarket(cs, "X/USDT", "1h", [{ timeframe: "1d", candles: up }, { timeframe: "1w", candles: up }]);
    const aDn = analyzeMarket(cs, "X/USDT", "1h", [{ timeframe: "1d", candles: down }, { timeframe: "1w", candles: down }]);
    expect(aUp.outlook.higher.map((h) => h.trend)).toEqual(["alcista", "alcista"]);
    expect(aUp.outlook.score).toBe(a0.outlook.score + 2);
    expect(aDn.outlook.score).toBe(a0.outlook.score - 2);
    // La misma temporalidad del gráfico y las series muy cortas se ignoran.
    expect(analyzeMarket(cs, "X/USDT", "1h", [{ timeframe: "1h", candles: up }, { timeframe: "1d", candles: up.slice(0, 20) }]).outlook.higher).toEqual([]);
  });

  it("trendOf: alcista, bajista y lateral", () => {
    expect(trendOf(Array.from({ length: 300 }, (_, i) => 100 + i))).toBe("alcista");
    expect(trendOf(Array.from({ length: 300 }, (_, i) => 500 - i))).toBe("bajista");
    expect(trendOf(Array.from({ length: 300 }, () => 100))).toBe("lateral");
    expect(trendOf([1, 2, 3])).toBe("lateral");
    // Menos de 200 velas (mensual, semanales cortos): sin EMA200 la tendencia igual se calcula.
    expect(trendOf(Array.from({ length: 80 }, (_, i) => 100 + i))).toBe("alcista");
    expect(trendOf(Array.from({ length: 80 }, (_, i) => 500 - i))).toBe("bajista");
    expect(trendOf(Array.from({ length: 80 }, () => 100))).toBe("lateral");
    expect(trendOf(Array.from({ length: 49 }, (_, i) => 100 + i))).toBe("lateral");
  });
});

describe("dibujo del análisis", () => {
  it("zigzag: giros alternados, cada tramo supera el umbral, y no usa velas futuras", () => {
    const cs = synth(600, 4);
    const sw = zigzag(cs, 2);
    expect(sw.length).toBeGreaterThan(2);
    for (let i = 1; i < sw.length; i++) {
      expect(sw[i].kind).not.toBe(sw[i - 1].kind);
      expect(sw[i].idx).toBeGreaterThan(sw[i - 1].idx);
      const hi = Math.max(sw[i].price, sw[i - 1].price), lo = Math.min(sw[i].price, sw[i - 1].price);
      expect((hi - lo) / hi * 100).toBeGreaterThanOrEqual(1.9);
    }
    // Los giros confirmados con 400 velas siguen estando al agregar las siguientes.
    const early = zigzag(cs.slice(0, 400), 2);
    expect(sw.slice(0, early.length)).toEqual(early);
  });

  it("majorSwings deja como mucho 9 giros", () => {
    for (let seed = 1; seed <= 8; seed++) expect(majorSwings(synth(700, seed), 0.5).swings.length).toBeLessThanOrEqual(9);
  });

  it("el camino proyectado empieza en el precio, termina en el objetivo y avanza en el tiempo", () => {
    const p = zigzagPath(100, 110, 1000, 60, 20);
    expect(p[0]).toEqual({ time: 1000, value: 100 });
    expect(p[p.length - 1]).toEqual({ time: 1000 + 60 * 20, value: 110 });
    for (let i = 1; i < p.length; i++) expect(p[i].time).toBeGreaterThan(p[i - 1].time);
    for (const pt of p) { expect(pt.value).toBeGreaterThanOrEqual(100); expect(pt.value).toBeLessThanOrEqual(110); }
  });

  it("zonas: soportes debajo del precio, resistencias arriba; objetivos solo en el futuro; todo determinístico", () => {
    for (let seed = 1; seed <= 10; seed++) {
      const cs = synth(500, seed * 11);
      const a = analyzeMarket(cs, "X/USDT", "1h");
      const d = a.drawing;
      const t0 = cs[cs.length - 1].time;
      for (const b of d.boxes) {
        expect(b.top).toBeGreaterThan(b.bottom);
        if (b.tone === "support") expect((b.top + b.bottom) / 2).toBeLessThan(a.price);
        if (b.tone === "resistance") expect((b.top + b.bottom) / 2).toBeGreaterThan(a.price);
        if (b.tone === "target-up" || b.tone === "target-down") {
          expect(b.fromTime).toBeGreaterThan(t0);
          expect(b.note).toBeTruthy();
        }
      }
      for (const s of d.swings) expect(s.time).toBeLessThanOrEqual(t0);
      const main = d.lines.filter((l) => l.tone === "path-main");
      expect(main.length).toBe(a.outlook.lean === "neutral" ? 0 : 1);
      if (d.fib) for (const f of d.fib.levels) {
        expect(f.price).toBeGreaterThanOrEqual(Math.min(d.fib.from.price, d.fib.to.price));
        expect(f.price).toBeLessThanOrEqual(Math.max(d.fib.from.price, d.fib.to.price));
      }
      expect(analyzeMarket(cs, "X/USDT", "1h").drawing).toEqual(d);
    }
    expect(buildDrawing({ candles: synth(10, 1), price: 100, atrPct: 1, levels: [], horizon: 20, lean: "neutral", bull: null, bear: null }).boxes).toEqual([]);
  });

  it("rsiSeries coincide en el extremo: todo sube da 100", () => {
    const r = rsiSeries(Array.from({ length: 40 }, (_, i) => 100 + i));
    expect(r[13]).toBeNull();
    expect(r[39]).toBe(100);
  });
});

describe("listPatterns y patternOutcome", () => {
  const mkP = (over: Partial<ChartPattern>): ChartPattern => ({
    name: "Doble piso", nameEn: "Double Bottom", type: "reversal", bias: "bullish", status: "confirmed", confidence: 70,
    entry: 105, stop: 95, target: 115, lines: [{ points: [{ time: 0, value: 100 }, { time: 10, value: 100 }], color: "#fff" }], description: "", ...over,
  });
  const bar = (time: number, close: number, high = close, low = close) => ({ time, open: close, high, low, close, volume: 1 });

  it("resultado: objetivo, stop, abierto; el empate cuenta como stop; sin ruptura no hay resultado", () => {
    const pre = Array.from({ length: 11 }, (_, i) => bar(i, 100));
    expect(patternOutcome(mkP({}), [...pre, bar(11, 106), bar(12, 110), bar(13, 116, 116, 110)])).toBe("objetivo");
    expect(patternOutcome(mkP({}), [...pre, bar(11, 106), bar(12, 94, 100, 94)])).toBe("stop");
    expect(patternOutcome(mkP({}), [...pre, bar(11, 106), bar(12, 100, 116, 94)])).toBe("stop");
    expect(patternOutcome(mkP({}), [...pre, bar(11, 106), bar(12, 107)])).toBe("abierto");
    expect(patternOutcome(mkP({}), [...pre, bar(11, 104)])).toBeNull();
    expect(patternOutcome(mkP({ target: undefined }), pre)).toBeNull();
    const bear = mkP({ bias: "bearish", entry: 95, stop: 105, target: 85 });
    expect(patternOutcome(bear, [...pre, bar(11, 94), bar(12, 84, 90, 84)])).toBe("objetivo");
  });

  it("no esconde ninguno: lista todos los detectados, primero los que se forman y al final los pasados", () => {
    for (let seed = 1; seed <= 10; seed++) {
      const cs = synth(500, seed * 13);
      const all = detectChartPatterns(cs, 40);
      const listed = listPatterns(all, cs, 30);
      expect(listed.length).toBe(all.length);
      const order = { formando: 0, vigente: 1, pasado: 2 } as const;
      for (let i = 1; i < listed.length; i++) expect(order[listed[i].phase]).toBeGreaterThanOrEqual(order[listed[i - 1].phase]);
      for (const x of listed) {
        expect(x.phase).toBe(patternPhase(x.p, cs, 30));
        if (x.phase === "formando") expect(x.outcome).toBeNull();
      }
    }
    expect(detectChartPatterns(synth(500, 3)).length).toBeLessThanOrEqual(8);
  });
});

describe("líneas de tendencia", () => {
  // Soporte horizontal en 100 definido por dos mínimos (velas 5 y 15). ATR 1, tolerancia 0,3.
  const bar = (i: number, close: number, low = close, high = close) => ({ time: 1000 + i * 60, open: close, high, low, close, volume: 1 });
  const A: Swing = { idx: 5, time: 1000 + 5 * 60, price: 100, kind: "low" };
  const B: Swing = { idx: 15, time: 1000 + 15 * 60, price: 100, kind: "low" };
  const base = () => Array.from({ length: 20 }, (_, i) => (i === 5 || i === 15 ? bar(i, 101, 100, 102) : bar(i, 103, 102, 104)));

  it("vigente: cuenta los toques (los dos giros y cada visita separada) y no marca ruptura", () => {
    const cs = [...base(), bar(20, 103, 102, 104), bar(21, 101, 100.1, 102), bar(22, 101, 100.2, 102), bar(23, 103, 102, 104)];
    const tl = readTrendline(cs, A, B, "soporte", 1, 20)!;
    expect(tl.state).toBe("vigente");
    expect(tl.touches.length).toBe(3); // velas 5, 15 y la visita 21-22 (una sola)
    expect(tl.breakPoint).toBeNull();
    expect(tl.barsSinceBreak).toBeNull();
    expect(tl.points[tl.points.length - 1].time).toBe(1000 + 23 * 60 + 60 * 20);
  });

  it("ruptura: un cierre del otro lado, más allá de la tolerancia; dentro de la tolerancia no cuenta", () => {
    const within = readTrendline([...base(), bar(20, 99.8, 99.5, 101)], A, B, "soporte", 1, 20)!;
    expect(within.state).toBe("vigente");
    const tl = readTrendline([...base(), bar(20, 99, 98.5, 101), bar(21, 98, 97.5, 98.8)], A, B, "soporte", 1, 20)!;
    expect(tl.state).toBe("ruptura");
    expect(tl.breakPoint).toEqual({ time: 1000 + 20 * 60, value: 100 });
    expect(tl.barsSinceBreak).toBe(1);
    expect(tl.touches.length).toBe(2);
  });

  it("retesteo: tras romper, vuelve a tocar la línea desde abajo y no la recupera", () => {
    const cs = [...base(), bar(20, 99, 98.5, 101), bar(21, 98, 97.5, 98.8), bar(22, 99.2, 98, 99.9), bar(23, 98, 97, 99)];
    const tl = readTrendline(cs, A, B, "soporte", 1, 20)!;
    expect(tl.state).toBe("retesteo");
    expect(tl.retestPoint!.time).toBe(1000 + 22 * 60);
  });

  it("ruptura falsa: cerró del otro lado pero hoy está otra vez del lado original", () => {
    const cs = [...base(), bar(20, 99, 98.5, 101), bar(21, 101, 99, 101.5)];
    const tl = readTrendline(cs, A, B, "soporte", 1, 20)!;
    expect(tl.state).toBe("ruptura falsa");
    expect(tl.retestPoint).toBeNull();
  });

  it("resistencia: espejo del soporte", () => {
    const hi = (i: number) => (i === 5 || i === 15 ? bar(i, 99, 98, 100) : bar(i, 97, 96, 98));
    const cs = [...Array.from({ length: 20 }, (_, i) => hi(i)), bar(20, 101, 99, 101.5), bar(21, 102, 101.2, 102.5)];
    const tl = readTrendline(cs, { ...A, kind: "high" }, { ...B, kind: "high" }, "resistencia", 1, 20)!;
    expect(tl.state).toBe("ruptura");
    expect(trendlineReasons([tl])[0].dir).toBe(1);
  });

  it("motivos: respetar no inclina; romper soporte empuja abajo; ruptura falsa de soporte empuja arriba", () => {
    const mk = (state: any, role: any) => ({ role, rising: true, state, touches: [{ time: 1, value: 1 }, { time: 2, value: 1 }], valueNow: 1, points: [], breakPoint: null, retestPoint: null, barsSinceBreak: null });
    expect(trendlineReasons([mk("vigente", "soporte")])[0].dir).toBe(0);
    expect(trendlineReasons([mk("ruptura", "soporte")])[0].dir).toBe(-1);
    expect(trendlineReasons([mk("retesteo", "soporte")])[0].dir).toBe(-1);
    expect(trendlineReasons([mk("ruptura falsa", "soporte")])[0].dir).toBe(1);
    expect(trendlineReasons([mk("ruptura falsa", "resistencia")])[0].dir).toBe(-1);
    expect(trendlineReasons([mk("vigente", "soporte")])[0].text).toContain("2 toques");
  });

  it("en series al azar: líneas cerca del precio, rupturas recientes, toques >= 2 antes de la ruptura, marcas en velas ya cerradas, sin velas futuras", () => {
    for (let seed = 1; seed <= 12; seed++) {
      const cs = synth(500, seed * 17);
      const a = analyzeMarket(cs, "X/USDT", "1h");
      const t0 = cs[cs.length - 1].time;
      for (const tl of a.drawing.trendlines) {
        expect(Math.abs(tl.valueNow - a.price)).toBeLessThanOrEqual(6 * (a.context.atrPct / 100) * a.price + 1e-9);
        if (tl.barsSinceBreak != null) expect(tl.barsSinceBreak).toBeLessThanOrEqual(BREAK_MAX_BARS);
        expect(tl.touches.length).toBeGreaterThanOrEqual(2);
        expect((tl.state === "vigente") === (tl.breakPoint == null)).toBe(true);
      }
      for (const m of a.drawing.marks) expect(m.time).toBeLessThanOrEqual(t0);
      for (const s of a.drawing.swings) if (s.struct) expect(["HH", "LH", "HL", "LL"]).toContain(s.struct);
      // Mismas velas, misma lectura; y lo que pasa después no cambia la lectura de la ventana.
      const sw = analysisSwings(cs, a.context.atrPct).swings;
      expect(readTrendlines(cs, sw, a.context.atrPct, 20)).toEqual(a.drawing.trendlines);
    }
  });
});

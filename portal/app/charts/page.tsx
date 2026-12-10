"use client";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createClient } from "@/lib/supabase";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import CandlestickChart, { Candle, EmaOverlay, Marker, HorizontalLine, TrendLine, type ChartHandle, type PatternZone, type ChartBox, type ChartLabel } from "@/components/CandlestickChart";
import { computeEMA, formatUsd } from "@/lib/utils";
import { computeProjection } from "@/lib/projection";
import { detectLevels, detectFVG, detectRejections, computeVolumeProfile, type PriceLevel, type FVGZone, type Rejection, type VolumeProfileBar } from "@/lib/patterns";
import { detectCandlePatterns, detectMarketStructure, type CandlePattern, type StructurePoint, type MarketStructure } from "@/lib/candlePatterns";
import { detectChartPatterns, listPatterns, type ChartPattern } from "@/lib/chartPatterns";
import { analyzeMarket, closedCandles, FRESH_BARS, type AnalysisResult, type HigherInput } from "@/lib/analyzer";
import { chartUnit, unitStats, statusOf, inMeasuredScope, indexLiveStats, type LiveIndex, type LiveStat } from "@/lib/evidence";
import AnalysisPanel from "@/components/AnalysisPanel";
import { CHART_HEIGHT, maximizedChartHeight } from "@/lib/layout";
import PatternCards, { type DrawnPattern } from "@/components/PatternCards";
import { Search, TrendingUp, TrendingDown, Minus, Clock, Eye, ShoppingCart, XCircle, Save, ChevronDown, ChevronUp, Maximize2, Minimize2 } from "lucide-react";


/** Id estable de un patrón dibujado (mismo id para la zona del gráfico y su tarjeta). */
function patternId(p: ChartPattern): string {
  const times = p.lines.flatMap((l) => l.points.map((pt) => pt.time));
  return `pt-${p.nameEn}-${p.bias}-${times[0] ?? ""}-${times[times.length - 1] ?? ""}-${p.entry ?? ""}-${p.stop ?? ""}`;
}

/** Color del dibujo de un patrón: ámbar si se está formando, verde o rojo según hacia dónde apunta, gris si ya es historia. */
function patternColor(d: DrawnPattern): string {
  if (d.phase === "pasado") return "#71717a";
  if (d.phase === "formando") return "#fbbf24";
  return d.p.bias === "bullish" ? "#34d399" : "#f87171";
}

const BOX_COLOR: Record<string, string> = { support: "#22d3ee", resistance: "#f472b6", "target-up": "#34d399", "target-down": "#f87171" };
const HIGHER_TFS = ["1d", "1w", "1M"];
const TF_ORDER = ["1m", "5m", "15m", "1h", "4h", "1d", "1w", "1M"];

const VERDICT_TEXT: Record<string, string> = { "SEÑAL": "text-emerald-400", OBSERVAR: "text-amber-400", "SIN_SEÑAL": "text-zinc-400" };
// Grouped and sorted alphabetically within each group
const UNIVERSE_CRYPTO_GROUPS: { label: string; symbols: string[] }[] = [
  { label: "Major", symbols: ["BTC/USDT", "ETH/USDT", "BNB/USDT", "SOL/USDT", "XRP/USDT"] },
  { label: "Layer 1", symbols: ["ADA/USDT", "APT/USDT", "ATOM/USDT", "AVAX/USDT", "DOT/USDT", "NEAR/USDT", "SEI/USDT", "SUI/USDT", "TIA/USDT"] },
  { label: "DeFi", symbols: ["ENA/USDT", "FET/USDT", "INJ/USDT", "LINK/USDT", "RENDER/USDT", "UNI/USDT"] },
  { label: "Otros", symbols: ["ARB/USDT", "DOGE/USDT", "FIL/USDT", "HYPE/USDT", "LTC/USDT", "MATIC/USDT", "OP/USDT", "PEPE/USDT", "TRX/USDT", "WLD/USDT"] },
];
const UNIVERSE_CRYPTO = UNIVERSE_CRYPTO_GROUPS.flatMap((g) => g.symbols);

const UNIVERSE_EQUITIES_GROUPS: { label: string; symbols: string[] }[] = [
  { label: "Índices", symbols: ["QQQ", "SPY", "VOO"] },
  { label: "Tech", symbols: ["AAPL", "AMZN", "AVGO", "GOOGL", "META", "MSFT", "NVDA", "TSLA"] },
  { label: "Sectores", symbols: ["AMD", "IBIT", "SMH", "XLE", "XLF", "XLK"] },
];
const UNIVERSE_EQUITIES = UNIVERSE_EQUITIES_GROUPS.flatMap((g) => g.symbols);

interface Trade {
  symbol: string;
  entry_at: string;
  exit_at: string;
  entry_price: number;
  exit_price: number;
  pnl_usd: number;
  exit_reason: string;
}

interface Position {
  symbol: string;
  pool: string;
  entry_price: number;
  stop_price: number;
  target_price: number;
  opened_at: string;
}

interface ScalperTrade {
  symbol: string;
  opened_at: string;
  closed_at: string | null;
  entry_price: number;
  exit_price: number | null;
  pnl_usd: number | null;
  exit_reason: string | null;
  entry_reason: string;
  stop_price: number;
  target_price: number;
  status: string;
}

interface StrategySignal {
  strategy_name: string;
  symbol: string;
  ts: string;
  action: string;
  entry_price: number;
  stop_price: number;
  target_price: number;
}

export default function ChartsPage() {
  const supabase = createClient();
  const router = useRouter();
  const chartRef = useRef<ChartHandle>(null);
  const [loading, setLoading] = useState(true);
  const [assetClass, setAssetClass] = useState<"crypto" | "equities">("crypto");
  const [symbol, setSymbol] = useState("BTC/USDT");
  const querySym = useRef<string | null>(null); // símbolo llegado por link pero fuera del universo fijo

  // Soporta links tipo /charts?symbol=SOL/USDT&tf=1m (desde histórico, decisiones, scalper)
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const q = params.get("symbol");
    const tf = params.get("tf");
    if (q) {
      if (UNIVERSE_EQUITIES.includes(q)) { setAssetClass("equities"); setSymbol(q); }
      else if (UNIVERSE_CRYPTO.includes(q)) { setAssetClass("crypto"); setSymbol(q); }
      else { querySym.current = q; setAssetClass(q.includes("/") ? "crypto" : "equities"); setSymbol(q); } // fuera del universo
    }
    if (tf && ["1m", "5m", "15m", "1h", "4h", "1d", "1w"].includes(tf)) {
      setTimeframe(tf);
      setLimit(defaultLimits[tf] || 120);
    }
  }, []);
  const [timeframe, setTimeframe] = useState("1h");
  const [showEMA20, setShowEMA20] = useState(true);
  const [showEMA50, setShowEMA50] = useState(true);
  const [showEMA200, setShowEMA200] = useState(true);
  const [showTrades, setShowTrades] = useState(true);
  const [showSignals, setShowSignals] = useState(true);
  const [showPositionLevels, setShowPositionLevels] = useState(true);
  const [showSR, setShowSR] = useState(false);
  const [showFVG, setShowFVG] = useState(false);
  const [showRejections, setShowRejections] = useState(false);
  const [showVolProfile, setShowVolProfile] = useState(false);
  const [showCandlePatterns, setShowCandlePatterns] = useState(false);
  const [showStructure, setShowStructure] = useState(false);
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [analysisOpen, setAnalysisOpen] = useState(false);
  const [savedAnalyses, setSavedAnalyses] = useState<AnalysisResult[]>([]);
  const [patternOverlay, setPatternOverlay] = useState<ChartPattern[]>([]);
  const [patternOverlayActive, setPatternOverlayActive] = useState(false);
  const [selectedZoneId, setSelectedZoneId] = useState<string | null>(null);
  const [patternOverlayWindow, setPatternOverlayWindow] = useState<Candle[]>([]);
  const [hoverZoneId, setHoverZoneId] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  // Los patrones dibujados pertenecen a un activo y una temporalidad: al cambiar, se limpian.
  useEffect(() => {
    setPatternOverlay([]); setPatternOverlayActive(false); setSelectedZoneId(null); setHoverZoneId(null);
  }, [symbol, timeframe]);
  // Medición prospectiva de los patrones avisados por el motor (vista v_pattern_shadow_stats). Si la vista no existe, queda vacío.
  const [liveStats, setLiveStats] = useState<LiveIndex>({});
  useEffect(() => {
    if (loading) return;
    supabase.from("v_pattern_shadow_stats").select("source,pattern_name,bias,n,wins,ev_net_pct,profit_factor,days")
      .then(({ data, error }) => { if (!error && data) setLiveStats(indexLiveStats(data as LiveStat[])); });
  }, [loading, supabase]);

  // Velas a mostrar por timeframe. Crypto viene directo de Binance (máx 1000 por pedido).
  const limitOptions: Record<string, number[]> = {
    "1m": [120, 240, 500, 1000],   // hasta ~16h
    "5m": [120, 288, 500, 1000],   // hasta ~3.5 días
    "15m": [200, 500, 1000],       // hasta ~10 días
    "1h": [200, 500, 1000],        // hasta ~6 semanas
    "4h": [200, 500, 1000],        // hasta ~5.5 meses
    "1d": [90, 365, 1000],         // hasta ~2.7 años
    "1w": [104, 260, 500],         // hasta ~9.5 años
  };
  // Por defecto ya se abre con historial amplio; el botón de 1000 trae el máximo de Binance.
  const defaultLimits: Record<string, number> = { "1m": 500, "5m": 500, "15m": 500, "1h": 500, "4h": 500, "1d": 365, "1w": 260 };
  const [limit, setLimit] = useState(defaultLimits[timeframe] || 500);

  const [candles, setCandles] = useState<Candle[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [signals, setSignals] = useState<StrategySignal[]>([]);
  const [scalperTrades, setScalperTrades] = useState<ScalperTrade[]>([]);
  const [lastPrice, setLastPrice] = useState<number | null>(null);
  const [candlesError, setCandlesError] = useState<string | null>(null);
  const dbErrRef = useRef<string | null>(null);

  useEffect(() => {
    supabase.auth.getSession().then(({ data: { session } }) => {
      if (!session) { router.push("/login"); return; }
      setLoading(false);
    });
  }, [router, supabase]);

  // Al cambiar asset class, cambiar el symbol default
  useEffect(() => {
    if (symbol === querySym.current) return;
    if (assetClass === "crypto" && !UNIVERSE_CRYPTO.includes(symbol)) {
      setSymbol("BTC/USDT");
    }
    if (assetClass === "equities" && !UNIVERSE_EQUITIES.includes(symbol)) {
      setSymbol("SPY");
    }
  }, [assetClass]);

  // Fetch de velas: primero intenta Binance para crypto, fallback a DB
  async function fetchFromBinance(tf: string, lim: number, sym: string = symbol): Promise<Candle[]> {
    const binanceSymbol = sym.replace("/", "");
    // api.binance.com y, si falla (límite de pedidos, bloqueo, corte), el espejo de datos públicos.
    for (const host of ["https://api.binance.com", "https://data-api.binance.vision"]) {
      try {
        const resp = await fetch(`${host}/api/v3/klines?symbol=${binanceSymbol}&interval=${tf}&limit=${lim}`, { signal: AbortSignal.timeout(8000) });
        if (!resp.ok) continue;
        const data = await resp.json();
        if (!Array.isArray(data) || data.length === 0) continue;
        return (data as any[]).map((k: any) => ({
          time: new Date(k[0]).toISOString(),
          open: Number(k[1]),
          high: Number(k[2]),
          low: Number(k[3]),
          close: Number(k[4]),
          volume: Number(k[5]),
        }));
      } catch {
        // prueba el siguiente host
      }
    }
    return [];
  }

  async function fetchCandles(): Promise<Candle[]> {
    // Crypto: siempre el historial completo de Binance (la DB solo tiene lo que el engine
    // guardó mientras estuvo prendido, con huecos). La DB queda como respaldo.
    if (assetClass === "crypto") {
      const fromBinance = await fetchFromBinance(timeframe, limit);
      if (fromBinance.length > 0) return fromBinance;
    }
    // Equities, o crypto si Binance no respondió
    const { data, error } = await supabase
      .from("ohlcv")
      .select("ts, open, high, low, close, volume")
      .eq("symbol", symbol)
      .eq("timeframe", timeframe)
      .order("ts", { ascending: false })
      .limit(limit);
    dbErrRef.current = error ? `Error de la base: ${error.message}` : null;
    if (!data || data.length === 0) return [];
    return [...data].reverse().map((r: any) => ({
      time: r.ts,
      open: Number(r.open),
      high: Number(r.high),
      low: Number(r.low),
      close: Number(r.close),
      volume: Number(r.volume),
    }));
  }

  /** Velas cerradas de las temporalidades mayores a la actual, para el contexto del análisis. Si alguna falla, se omite. */
  async function fetchHigher(sym: string, tf: string, cls: "crypto" | "equities"): Promise<HigherInput[]> {
    const wanted = HIGHER_TFS.filter((h) => TF_ORDER.indexOf(h) > TF_ORDER.indexOf(tf));
    const res = await Promise.all(wanted.map(async (h): Promise<HigherInput | null> => {
      let cs: Candle[] = [];
      if (cls === "crypto") cs = await fetchFromBinance(h, 260, sym);
      if (cs.length === 0 && h !== "1M") {
        const { data } = await supabase.from("ohlcv").select("ts, close").eq("symbol", sym).eq("timeframe", h).order("ts", { ascending: false }).limit(260);
        cs = (data ?? []).reverse().map((r: any) => ({ time: r.ts, open: Number(r.close), high: Number(r.close), low: Number(r.close), close: Number(r.close) }));
      }
      // Solo velas cerradas. La mensual no tiene duración fija: su última vela se descarta siempre.
      const closed = h === "1M" ? cs.slice(0, -1) : closedCandles(cs, h);
      return closed.length > 1 ? { timeframe: h, candles: closed } : null;
    }));
    return res.filter((x): x is HigherInput => x != null);
  }

  useEffect(() => {
    if (loading) return;
    let cancelled = false;
    async function load() {
      const [candleData, tradesRes, posRes, sigRes, scalperRes] = await Promise.all([
        fetchCandles(),
        supabase.from("trades").select("*").eq("symbol", symbol).order("exit_at", { ascending: false }).limit(100),
        supabase.from("positions").select("*").eq("symbol", symbol),
        supabase.from("strategy_signals").select("*").eq("symbol", symbol).neq("action", "NONE").order("ts", { ascending: false }).limit(50),
        supabase.from("scalper_trades").select("*").eq("symbol", symbol).order("opened_at", { ascending: false }).limit(50),
      ]);
      if (cancelled) return; // cambió activo/temporalidad mientras esperaba: descartar
      // Un refresco que falla (Binance y base vacías) no debe borrar un gráfico que ya se ve.
      if (candleData.length > 0) { setCandles(candleData); setCandlesError(null); }
      else setCandlesError(dbErrRef.current ?? "Binance y la base no devolvieron velas (revisá la sesión o la conexión).");
      if (candleData.length > 0) setLastPrice(candleData[candleData.length - 1].close);
      if (tradesRes.data) setTrades(tradesRes.data as Trade[]);
      if (posRes.data) setPositions(posRes.data as Position[]);
      if (sigRes.data) setSignals(sigRes.data as StrategySignal[]);
      if (scalperRes.data) setScalperTrades(scalperRes.data as ScalperTrade[]);
    }
    setCandles([]); setCandlesError(null); setLastPrice(null); // cambió activo/temporalidad: no mostrar velas del anterior
    load();
    // Refresh faster on 1m/5m (10s) vs normal (30s)
    const refreshMs = timeframe === "1m" ? 10000 : timeframe === "5m" ? 15000 : 30000;
    const iv = setInterval(load, refreshMs);
    return () => { cancelled = true; clearInterval(iv); };
  }, [loading, symbol, timeframe, limit, supabase]);

  // EMAs
  const emas: EmaOverlay[] = useMemo(() => {
    if (candles.length === 0) return [];
    const closes = candles.map((c) => c.close);
    const result: EmaOverlay[] = [];
    if (showEMA20) {
      const vals = computeEMA(closes, 20);
      result.push({
        period: 20,
        color: "#60a5fa",
        values: candles.map((c, i) => vals[i] !== null ? { time: c.time, value: vals[i]! } : null).filter(Boolean) as any,
      });
    }
    if (showEMA50) {
      const vals = computeEMA(closes, 50);
      result.push({
        period: 50,
        color: "#f59e0b",
        values: candles.map((c, i) => vals[i] !== null ? { time: c.time, value: vals[i]! } : null).filter(Boolean) as any,
      });
    }
    if (showEMA200) {
      const vals = computeEMA(closes, 200);
      result.push({
        period: 200,
        color: "#ec4899",
        values: candles.map((c, i) => vals[i] !== null ? { time: c.time, value: vals[i]! } : null).filter(Boolean) as any,
      });
    }
    return result;
  }, [candles, showEMA20, showEMA50, showEMA200]);

  // Patrones detectados client-side (deben ir antes de markers que los usa)
  const priceLevels: PriceLevel[] = useMemo(() => {
    if (!showSR || candles.length < 20) return [];
    return detectLevels(candles, 5, 0.005, 2, 8);
  }, [candles, showSR]);

  const fvgZones: FVGZone[] = useMemo(() => {
    if (!showFVG || candles.length < 5) return [];
    return detectFVG(candles, 0.002);
  }, [candles, showFVG]);

  const rejectionCandles: Rejection[] = useMemo(() => {
    if (!showRejections || candles.length < 5 || priceLevels.length === 0) return [];
    return detectRejections(candles, priceLevels, 2.0, 0.005);
  }, [candles, priceLevels, showRejections]);

  const volProfile: VolumeProfileBar[] = useMemo(() => {
    if (!showVolProfile || candles.length < 10) return [];
    return computeVolumeProfile(candles, 24);
  }, [candles, showVolProfile]);

  // Candle patterns — solo los significativos (strength ≥ 2), últimas 15 velas
  const candlePatterns: CandlePattern[] = useMemo(() => {
    if (!showCandlePatterns || candles.length < 10) return [];
    return detectCandlePatterns(candles, 15).filter((p) => p.strength >= 2);
  }, [candles, showCandlePatterns]);

  // Market structure (HH/HL/LH/LL)
  const marketStructure: MarketStructure = useMemo(() => {
    if (!showStructure || candles.length < 20) return { points: [], trend: "ranging" as const, description: "" };
    return detectMarketStructure(candles, 5);
  }, [candles, showStructure]);

  // Patrones que se dibujan: con el botón Patrones, TODOS los detectados en las velas visibles
  // (primero los que se están formando, después los vigentes, al final los pasados). Si no, los activos del análisis.
  const drawnPatterns: DrawnPattern[] = useMemo(() => {
    const mk = (p: ChartPattern, phase: DrawnPattern["phase"], outcome: DrawnPattern["outcome"]): DrawnPattern => {
      const stats = unitStats(chartUnit(p.nameEn, p.bias));
      return { id: patternId(p), p, stats, status: statusOf(stats), phase, outcome };
    };
    if (patternOverlayActive) {
      return listPatterns(patternOverlay, patternOverlayWindow, FRESH_BARS).map((x) => mk(x.p, x.phase, x.outcome));
    }
    if (analysis && analysis.symbol === symbol && analysis.timeframe === timeframe) {
      return analysis.findings.filter((f) => f.pattern).map((f) => mk(f.pattern!, f.phase ?? "vigente", null));
    }
    return [];
  }, [patternOverlayActive, patternOverlay, patternOverlayWindow, analysis, symbol, timeframe]);

  // El dibujo del análisis y el de Patrones no se superponen: con Patrones activo se ve solo Patrones.
  const liveAnalysis = !patternOverlayActive && analysis && analysis.symbol === symbol && analysis.timeframe === timeframe ? analysis : null;
  const focusZoneId = selectedZoneId ?? hoverZoneId;
  const viewKey = useRef("");
  viewKey.current = `${symbol}|${timeframe}`;
  // El panel muestra precios: solo se ve si corresponde al activo y la temporalidad en pantalla.
  const panelAnalysis = analysis && analysis.symbol === symbol && analysis.timeframe === timeframe ? analysis : null;

  const selectedFindingId = useMemo(() => {
    if (!analysis || !selectedZoneId) return null;
    return analysis.findings.find((f) => f.pattern && patternId(f.pattern) === selectedZoneId)?.id ?? null;
  }, [analysis, selectedZoneId]);

  // Rango esperado a 20 velas: banda por volatilidad alrededor del precio (es lo único con cobertura medida).
  const projection = useMemo(
    () => (liveAnalysis && candles.length >= 20 ? computeProjection(closedCandles(candles, timeframe)) : null),
    [liveAnalysis, candles, timeframe],
  );

  // Líneas: análisis (giros, tendencias, camino proyectado) + banda + estructura (toggle) + patrones
  const trendLines: TrendLine[] = useMemo(() => {
    const lines: TrendLine[] = [];

    if (projection) {
      lines.push({ points: projection.flatUpper, color: "#71717a", lineWidth: 1, lineStyle: 1 as any });
      lines.push({ points: projection.flatLower, color: "#71717a", lineWidth: 1, lineStyle: 1 as any });
    }

    if (liveAnalysis) {
      const dimAll = focusZoneId != null;
      for (const l of liveAnalysis.drawing.lines) {
        if (l.points.length < 2) continue;
        const [color, lineWidth, lineStyle] =
          l.tone === "zigzag" ? ["#e4e4e7", 2, 0]
          : l.tone === "line-support" ? ["#4ade80", 2, l.dashed ? 2 : 0]
          : l.tone === "line-resistance" ? ["#f87171", 2, l.dashed ? 2 : 0]
          : l.tone === "path-main" ? ["#ffffff", 2, 0]
          : ["#d4d4d8", 1, 2];
        lines.push({ points: l.points, color: color + (dimAll ? "40" : ""), lineWidth: lineWidth as number, lineStyle: lineStyle as any });
      }
    }

    // Structure channels from market structure pivots
    if (showStructure && marketStructure.points.length >= 3) {
      const highs = marketStructure.points.filter((p) => p.label === "HH" || p.label === "LH").slice(-3);
      const lows = marketStructure.points.filter((p) => p.label === "HL" || p.label === "LL").slice(-3);
      if (highs.length >= 2) {
        lines.push({
          points: highs.map((p) => ({ time: p.time, value: p.price })),
          color: marketStructure.trend === "uptrend" ? "#10b98160" : "#ef444460",
          lineWidth: 1,
          lineStyle: 2 as any, // Dashed
        });
      }
      if (lows.length >= 2) {
        lines.push({
          points: lows.map((p) => ({ time: p.time, value: p.price })),
          color: marketStructure.trend === "uptrend" ? "#34d39960" : "#f8717160",
          lineWidth: 1,
          lineStyle: 2 as any,
        });
      }
    }

    // Patrones: el color dice la fase y el sentido; la medición va en la tarjeta.
    // El elegido (click o cursor encima) se resalta; los demás se atenúan. Los pasados van siempre tenues.
    for (const d of drawnPatterns) {
      const dim = focusZoneId != null ? focusZoneId !== d.id : d.phase === "pasado";
      const color = patternColor(d) + (dim ? "55" : "");
      for (const pl of d.p.lines) {
        lines.push({
          points: pl.points,
          color,
          lineWidth: focusZoneId === d.id ? 2 : 1,
          lineStyle: pl.style === "dotted" ? 1 as any : pl.style === "dashed" ? 2 as any : 0 as any,
        });
      }
    }

    return lines;
  }, [projection, showStructure, marketStructure, drawnPatterns, focusZoneId, liveAnalysis]);

  // Markers: trades (entry + exit) y signals
  const markers: Marker[] = useMemo(() => {
    const m: Marker[] = [];
    if (showTrades) {
      for (const t of trades) {
        m.push({
          time: t.entry_at,
          position: "belowBar",
          color: "#84cc16",
          shape: "arrowUp",
          text: `BUY $${t.entry_price.toFixed(2)}`,
        });
        m.push({
          time: t.exit_at,
          position: "aboveBar",
          color: t.pnl_usd >= 0 ? "#10b981" : "#ef4444",
          shape: "arrowDown",
          text: `${t.exit_reason.toUpperCase()} $${t.exit_price.toFixed(2)} (${t.pnl_usd >= 0 ? "+" : ""}$${t.pnl_usd.toFixed(2)})`,
        });
      }
    }
    if (showSignals) {
      for (const s of signals) {
        if (s.action === "BUY") {
          m.push({
            time: s.ts,
            position: "belowBar",
            color: "#06b6d4",
            shape: "circle",
            text: `SIG ${s.strategy_name}`,
          });
        }
      }
    }
    // Scalper trades — well-marked entries and exits
    if (showTrades) {
      for (const st of scalperTrades) {
        // Entry marker — always shown
        const isShort = st.entry_reason?.toLowerCase().includes("short");
        m.push({
          time: st.opened_at,
          position: isShort ? "aboveBar" : "belowBar",
          color: "#fbbf24",
          shape: isShort ? "arrowDown" : "arrowUp",
          text: `${isShort ? "SHORT" : "LONG"} $${Number(st.entry_price).toFixed(2)}`,
        });
        // Exit marker — only if closed
        if (st.status === "closed" && st.closed_at && st.exit_price != null) {
          const pnl = Number(st.pnl_usd ?? 0);
          m.push({
            time: st.closed_at,
            position: isShort ? "belowBar" : "aboveBar",
            color: pnl >= 0 ? "#10b981" : "#ef4444",
            shape: isShort ? "arrowUp" : "arrowDown",
            text: `${(st.exit_reason ?? "close").toUpperCase()} ${pnl >= 0 ? "+" : ""}$${pnl.toFixed(2)}`,
          });
        }
      }
    }
    // Rejection candles
    if (showRejections) {
      for (const r of rejectionCandles) {
        m.push({
          time: r.time,
          position: r.kind === "bullish" ? "belowBar" : "aboveBar",
          color: r.kind === "bullish" ? "#22d3ee" : "#f472b6",
          shape: "circle",
          text: `${r.kind === "bullish" ? "↑" : "↓"} wick ${r.wickRatio.toFixed(1)}×`,
        });
      }
    }

    // Análisis actual: marcador solo si hay algo para mirar. "Sin señal" no ensucia el gráfico.
    if (analysis && analysis.verdict !== "SIN_SEÑAL" && analysis.symbol === symbol && analysis.timeframe === timeframe && candles.length > 0) {
      const lastCandle = candles[candles.length - 1];
      m.push({
        time: lastCandle.time,
        position: analysis.side === "short" ? "aboveBar" : "belowBar",
        color: analysis.verdict === "SEÑAL" ? (analysis.side === "long" ? "#10b981" : "#ef4444") : "#f59e0b",
        shape: analysis.verdict === "SEÑAL" ? (analysis.side === "long" ? "arrowUp" : "arrowDown") : "circle",
        text: analysis.headline,
      });
    }

    // Candlestick pattern markers — compactos, solo nombre corto
    if (showCandlePatterns) {
      for (const cp of candlePatterns) {
        const c = candles[cp.idx];
        if (!c) continue;
        // Nombre corto para no saturar
        const shortName = cp.nameEn === "Marubozu" ? "MRB" :
          cp.nameEn === "Hammer" ? "HMR" : cp.nameEn === "Shooting Star" ? "SS" :
          cp.nameEn === "Bullish Engulfing" ? "ENG↑" : cp.nameEn === "Bearish Engulfing" ? "ENG↓" :
          cp.nameEn === "Dark Cloud Cover" ? "DCC" : cp.nameEn === "Harami" ? "HRM" : cp.nameEn.slice(0, 3);
        m.push({
          time: c.time,
          position: cp.bias === "bullish" ? "belowBar" : "aboveBar",
          color: cp.bias === "bullish" ? "#34d399" : "#fb923c",
          shape: cp.strength >= 3 ? "arrowUp" : "circle",
          text: shortName,
        });
      }
    }

    // Market structure labels (HH/HL/LH/LL)
    if (showStructure) {
      const structColors: Record<string, string> = {
        HH: "#10b981", HL: "#34d399",
        LH: "#ef4444", LL: "#f87171",
      };
      for (const sp of marketStructure.points) {
        const c = candles[sp.idx];
        if (!c) continue;
        const isHigh = sp.label === "HH" || sp.label === "LH";
        m.push({
          time: c.time,
          position: isHigh ? "aboveBar" : "belowBar",
          color: structColors[sp.label] || "#a78bfa",
          shape: "square",
          text: sp.label,
        });
      }
    }

    // Pattern overlay: no markers needed — zone labels at the top show pattern names

    // Sort markers by time (lightweight-charts lo exige)
    m.sort((a, b) => {
      const ta = typeof a.time === "string" ? new Date(a.time).getTime() : a.time;
      const tb = typeof b.time === "string" ? new Date(b.time).getTime() : b.time;
      return ta - tb;
    });
    return m;
  }, [trades, signals, scalperTrades, showTrades, showSignals, showRejections, rejectionCandles, analysis, symbol, candles, showCandlePatterns, candlePatterns, showStructure, marketStructure]);

  // Zonas de patrón en la barra superior del gráfico. Color por evidencia, no por tipo de patrón.
  const patternZones: PatternZone[] = useMemo(() => {
    const zones: PatternZone[] = [];
    for (const d of drawnPatterns) {
      const allTimes = d.p.lines.flatMap((l) => l.points.map((pt) => pt.time));
      if (allTimes.length < 2) continue;
      zones.push({ id: d.id, name: d.p.name, color: patternColor(d), fromTime: allTimes[0], toTime: allTimes[allTimes.length - 1] });
    }
    return zones;
  }, [drawnPatterns]);

  // Horizontal lines: posiciones + soportes/resistencias + FVGs + Volume Profile POC
  const horizontalLines: HorizontalLine[] = useMemo(() => {
    const lines: HorizontalLine[] = [];

    if (showPositionLevels) {
      for (const p of positions) {
        lines.push({ price: p.entry_price, color: "#a1a1aa", title: `entry [${p.pool}]` });
        lines.push({ price: p.stop_price, color: "#ef4444", title: "stop" });
        lines.push({ price: p.target_price, color: "#10b981", title: "target" });
      }
      // Scalper open trades — show entry/stop/target lines
      for (const st of scalperTrades) {
        if (st.status !== "open") continue;
        lines.push({ price: Number(st.entry_price), color: "#fbbf24", title: "⚡ scalper entry" });
        lines.push({ price: Number(st.stop_price), color: "#ef4444", title: "⚡ stop" });
        lines.push({ price: Number(st.target_price), color: "#10b981", title: "⚡ target" });
      }
    }

    // Soportes y resistencias — solo los 2 más cercanos al precio actual (1 soporte + 1 resistencia)
    if (candles.length > 0) {
      const curPrice = candles[candles.length - 1].close;
      const supports = priceLevels.filter((l) => l.kind === "support").sort((a, b) => b.price - a.price);
      const resistances = priceLevels.filter((l) => l.kind === "resistance").sort((a, b) => a.price - b.price);
      const nearSup = supports.find((s) => s.price < curPrice);
      const nearRes = resistances.find((r) => r.price > curPrice);
      if (nearSup) lines.push({ price: nearSup.price, color: "#22d3ee", title: `S ${nearSup.touches}t`, lineStyle: 2 });
      if (nearRes) lines.push({ price: nearRes.price, color: "#f472b6", title: `R ${nearRes.touches}t`, lineStyle: 2 });
    }

    // FVG: solo el gap más cercano al precio (no todos)
    if (fvgZones.length > 0 && candles.length > 0) {
      const curPrice = candles[candles.length - 1].close;
      const nearest = fvgZones.reduce((best, fvg) => {
        const dist = Math.min(Math.abs(fvg.top - curPrice), Math.abs(fvg.bottom - curPrice));
        const bestDist = Math.min(Math.abs(best.top - curPrice), Math.abs(best.bottom - curPrice));
        return dist < bestDist ? fvg : best;
      });
      const color = nearest.kind === "bullish" ? "#22d3ee40" : "#f472b640";
      lines.push({ price: nearest.top, color, title: `FVG ${nearest.kind === "bullish" ? "↑" : "↓"}`, lineStyle: 1 });
      lines.push({ price: nearest.bottom, color, title: "", lineStyle: 1 });
    }

    // Volume Profile POC
    if (showVolProfile) {
      const poc = volProfile.find((b) => b.isPOC);
      if (poc) {
        lines.push({ price: poc.priceLevel, color: "#fbbf24", title: `POC (${poc.pct.toFixed(0)}%)`, lineStyle: 0 });
      }
    }

    // Análisis: nivel de ruptura, retrocesos de Fibonacci del tramo principal y precio más negociado
    if (liveAnalysis) {
      const dr = liveAnalysis.drawing;
      if (dr.breakout) lines.push({ price: dr.breakout.price, color: "#fde047", title: dr.breakout.up ? "ruptura alcista" : "ruptura bajista", lineStyle: 2, axisLabel: true });
      if (dr.fib) for (const f of dr.fib.levels) lines.push({ price: f.price, color: "#f8717199", title: f.ratio.toString().replace(".", ","), lineStyle: 1, axisLabel: true });
      if (dr.poc != null && !showVolProfile) lines.push({ price: dr.poc, color: "#fbbf2499", title: "más volumen", lineStyle: 1 });
    }

    // Niveles del patrón elegido: entrada, stop y objetivo (solo uno a la vez, para no saturar)
    const sel = drawnPatterns.find((d) => d.id === focusZoneId);
    if (sel) {
      if (sel.p.entry != null) lines.push({ price: sel.p.entry, color: "#e4e4e7", title: "entrada", lineStyle: 2 });
      if (sel.p.stop != null) lines.push({ price: sel.p.stop, color: "#ef4444", title: "stop", lineStyle: 2 });
      if (sel.p.target != null) lines.push({ price: sel.p.target, color: "#10b981", title: "objetivo", lineStyle: 2 });
    }

    return lines;
  }, [positions, showPositionLevels, priceLevels, fvgZones, volProfile, showVolProfile, drawnPatterns, focusZoneId, liveAnalysis]);

  // Cajas (zonas y objetivos) y letras de los giros del análisis
  const chartBoxes: ChartBox[] = useMemo(() => {
    if (!liveAnalysis) return [];
    return liveAnalysis.drawing.boxes.map((b) => ({ ...b, color: BOX_COLOR[b.tone] }));
  }, [liveAnalysis]);
  const chartLabels: ChartLabel[] = useMemo(() => {
    if (!liveAnalysis) return [];
    const out: ChartLabel[] = liveAnalysis.drawing.swings.filter((sw) => sw.label).map((sw) => ({
      id: `sw-${sw.time}`, time: sw.time, price: sw.price, text: sw.struct ? `${sw.label} ${sw.struct}` : sw.label!, color: "#7dd3fc", above: sw.kind === "high",
    }));
    // Toques de las líneas de tendencia (círculos) y sus eventos (ruptura, retesteo).
    for (const m of liveAnalysis.drawing.marks) {
      const color = m.tone === "soporte" ? "#4ade80" : "#f87171";
      out.push(m.kind === "touch"
        ? { id: m.id, time: m.time, price: m.price, text: m.text, color, above: false, center: true }
        : { id: m.id, time: m.time, price: m.price, text: m.text.toUpperCase(), color: m.id.startsWith("name-") ? color : "#fde047", above: m.tone === "resistencia", small: true });
    }
    return out;
  }, [liveAnalysis]);

  // Pantalla completa dentro del navegador: el bloque del gráfico ocupa toda la ventana. Esc o el botón para salir.
  const [maximized, setMaximized] = useState(false);
  const [chartHeight, setChartHeight] = useState(CHART_HEIGHT);
  const chartRowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!maximized) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMaximized(false); };
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); document.body.style.overflow = prevOverflow; };
  }, [maximized]);
  useLayoutEffect(() => {
    if (!maximized) { setChartHeight(CHART_HEIGHT); return; }
    const fit = () => {
      const top = chartRowRef.current?.getBoundingClientRect().top ?? 0;
      setChartHeight(maximizedChartHeight(window.innerHeight, top));
    };
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [maximized, loading]);

  if (loading) return null;

  const baseGroups = assetClass === "crypto" ? UNIVERSE_CRYPTO_GROUPS : UNIVERSE_EQUITIES_GROUPS;
  const groups = baseGroups.some((g) => g.symbols.includes(symbol)) ? baseGroups : [...baseGroups, { label: "Otro", symbols: [symbol] }];

  return (
    <Shell current="charts">
      <div className="space-y-4">
        <div className={maximized ? "fixed inset-0 z-50 bg-zinc-950 p-3 space-y-2 overflow-y-auto" : "space-y-4"}>
        {/* Controles */}
        <div className="border border-zinc-800 bg-zinc-950 p-3 flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-1">
            {(["crypto", "equities"] as const).map((cls) => (
              <button key={cls} onClick={() => setAssetClass(cls)}
                className={`text-[10px] uppercase tracking-wider px-2 py-1 border ${assetClass === cls ? "border-lime-500 text-lime-400 bg-lime-950/30" : "border-zinc-800 text-zinc-500 hover:text-zinc-300"}`}>
                {cls}
              </button>
            ))}
          </div>

          <select value={symbol} onChange={(e) => setSymbol(e.target.value)}
            className="bg-black border border-zinc-800 px-2 py-1 text-xs text-zinc-100 focus:border-lime-500 outline-none font-mono">
            {groups.map((g) => (
              <optgroup key={g.label} label={g.label}>
                {g.symbols.map((s) => <option key={s} value={s}>{s}</option>)}
              </optgroup>
            ))}
          </select>

          <div className="flex items-center gap-1">
            {(assetClass === "equities" ? ["15m", "1h", "1d"] : ["1m", "5m", "15m", "1h", "4h", "1d", "1w"]).map((tf) => (
              <button key={tf} onClick={() => { setTimeframe(tf); setLimit(defaultLimits[tf] || 500); }}
                className={`text-[10px] uppercase tracking-wider px-2 py-1 border ${timeframe === tf ? "border-lime-500 text-lime-400 bg-lime-950/30" : "border-zinc-800 text-zinc-500 hover:text-zinc-300"}`}>
                {tf}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1 ml-2">
            {(limitOptions[timeframe] || [100, 200, 500]).map((n) => (
              <button key={n} onClick={() => setLimit(n)}
                className={`text-[10px] uppercase tracking-wider px-2 py-1 border ${limit === n ? "border-zinc-500 text-zinc-200 bg-zinc-900" : "border-zinc-900 text-zinc-600 hover:text-zinc-300"}`}>
                {n}
              </button>
            ))}
          </div>

          {candles.length > 1 && (
            <span className="text-[10px] text-zinc-600 font-mono tabular-nums ml-2">
              {(() => {
                const fmt = (t: number | string) => {
                  const d = typeof t === "string" ? new Date(t) : new Date(t * 1000);
                  return d.toLocaleDateString("es-AR", { day: "2-digit", month: "short" }) + " " + d.toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", hour12: false });
                };
                return `${fmt(candles[0].time)} → ${fmt(candles[candles.length - 1].time)}`;
              })()}
            </span>
          )}

          <button onClick={async () => {
              if (candles.length < 20 || analyzing) return;
              // Solo velas cerradas, como en la medición (la última de Binance todavía se está formando).
              const sym = symbol, tf = timeframe;
              const closed = closedCandles(candles, tf);
              setAnalyzing(true);
              let higher: HigherInput[] = [];
              try { higher = await fetchHigher(sym, tf, assetClass); } catch { higher = []; }
              setAnalyzing(false);
              // Si mientras tanto cambió el activo o la temporalidad, este análisis ya no corresponde.
              if (viewKey.current !== `${sym}|${tf}`) return;
              setAnalysis(analyzeMarket(closed, sym, tf, higher));
              setAnalysisOpen(true);
              setSelectedZoneId(null);
              setPatternOverlay([]); setPatternOverlayActive(false);
              // El análisis dibuja sus propias zonas: se apagan las líneas sueltas de soporte y resistencia.
              setShowSR(false);
            }}
            disabled={candles.length < 20 || analyzing}
            title="Dibuja el análisis técnico del gráfico: giros, zonas, niveles y el camino proyectado"
            className="flex items-center gap-1.5 border border-violet-700 bg-violet-950/30 px-3 py-1 text-[10px] uppercase tracking-wider text-violet-300 hover:bg-violet-950/50 hover:border-violet-500 transition-colors disabled:opacity-30">
            <Search className="w-3 h-3" /> {analyzing ? "Analizando" : "Analizar"}
          </button>

          <button onClick={() => {
              if (candles.length < 20) return;
              if (patternOverlayActive) {
                setPatternOverlay([]);
                setPatternOverlayActive(false);
                setSelectedZoneId(null);
              } else {
                // Detectar patrones solo en las velas VISIBLES en pantalla
                let visibleCandles = candles;
                const range = chartRef.current?.getVisibleRange();
                if (range && range.to - range.from >= 15) {
                  visibleCandles = candles.slice(range.from, range.to + 1);
                }
                visibleCandles = closedCandles(visibleCandles, timeframe);
                setPatternOverlay(detectChartPatterns(visibleCandles, 40));
                setPatternOverlayWindow(visibleCandles);
                setPatternOverlayActive(true);
              }
            }}
            disabled={candles.length < 20}
            title="Dibuja todos los patrones del gráfico visible: los que se están formando, los vigentes y los pasados"
            className={`flex items-center gap-1.5 border px-3 py-1 text-[10px] uppercase tracking-wider transition-colors disabled:opacity-30 ${
              patternOverlayActive
                ? "border-cyan-500 text-cyan-300 bg-cyan-950/40"
                : "border-cyan-800 bg-cyan-950/20 text-cyan-400 hover:bg-cyan-950/40 hover:border-cyan-600"
            }`}>
            <Eye className="w-3 h-3" /> {patternOverlayActive ? "Limpiar" : "Patrones"}
          </button>

          <button onClick={() => setMaximized((v) => !v)}
            title={maximized ? "Volver a la vista normal (Esc)" : "Ver el gráfico ocupando toda la ventana del navegador"}
            aria-pressed={maximized}
            className={`flex items-center gap-1.5 border px-3 py-1 text-[10px] uppercase tracking-wider transition-colors ${
              maximized ? "border-zinc-400 text-zinc-100 bg-zinc-800" : "border-zinc-700 text-zinc-400 hover:text-zinc-100 hover:border-zinc-500"
            }`}>
            {maximized ? <Minimize2 className="w-3 h-3" /> : <Maximize2 className="w-3 h-3" />} {maximized ? "Salir" : "Pantalla completa"}
          </button>

          <div className="ml-auto flex items-center gap-2 text-[11px] text-zinc-500">
            {lastPrice != null && (
              <span>Last: <span className="text-zinc-100 tabular-nums">${lastPrice.toFixed(2)}</span></span>
            )}
            <span className="text-zinc-700">·</span>
            <span>{candles.length} candles</span>
          </div>
        </div>

        {/* Toggles */}
        <div className="flex flex-wrap gap-2 text-[10px] items-center">
          <button onClick={() => {
            const anyOn = showEMA20 || showEMA50 || showEMA200 || showTrades || showSignals || showPositionLevels || showSR || showFVG || showRejections || showVolProfile || showCandlePatterns || showStructure;
            const next = !anyOn;
            setShowEMA20(next); setShowEMA50(next); setShowEMA200(next);
            setShowTrades(next); setShowSignals(next); setShowPositionLevels(next);
            setShowSR(next); setShowFVG(next); setShowRejections(next);
            setShowVolProfile(next); setShowCandlePatterns(next); setShowStructure(next);
          }}
            className="border border-zinc-700 px-2 py-1 text-zinc-500 hover:text-zinc-200 hover:border-zinc-500 uppercase tracking-wider transition-colors">
            {(showEMA20 || showEMA50 || showEMA200 || showTrades || showSignals || showPositionLevels || showSR || showFVG || showRejections || showVolProfile || showCandlePatterns || showStructure) ? "Limpiar" : "Mostrar"}
          </button>
          <span className="text-zinc-800">|</span>
          <Toggle label="EMA 20" active={showEMA20} onToggle={() => setShowEMA20(!showEMA20)} color="#60a5fa" />
          <Toggle label="EMA 50" active={showEMA50} onToggle={() => setShowEMA50(!showEMA50)} color="#f59e0b" />
          <Toggle label="EMA 200" active={showEMA200} onToggle={() => setShowEMA200(!showEMA200)} color="#ec4899" />
          <Toggle label="Trades" active={showTrades} onToggle={() => setShowTrades(!showTrades)} color="#84cc16" />
          <Toggle label="Signals" active={showSignals} onToggle={() => setShowSignals(!showSignals)} color="#06b6d4" />
          <Toggle label="Pos" active={showPositionLevels} onToggle={() => setShowPositionLevels(!showPositionLevels)} color="#a1a1aa" />
          <span className="text-zinc-800">|</span>
          <Toggle label="S/R" active={showSR} onToggle={() => setShowSR(!showSR)} color="#22d3ee" />
          <Toggle label="FVG" active={showFVG} onToggle={() => setShowFVG(!showFVG)} color="#22d3ee" />
          <Toggle label="Rechazo" active={showRejections} onToggle={() => setShowRejections(!showRejections)} color="#f472b6" />
          <Toggle label="Vol" active={showVolProfile} onToggle={() => setShowVolProfile(!showVolProfile)} color="#fbbf24" />
          <span className="text-zinc-800">|</span>
          <Toggle label="Velas" active={showCandlePatterns} onToggle={() => setShowCandlePatterns(!showCandlePatterns)} color="#34d399" />
          <Toggle label="Estructura" active={showStructure} onToggle={() => setShowStructure(!showStructure)} color="#818cf8" />
        </div>

        {/* Chart + Drawer lateral */}
        <div className="flex gap-0" ref={chartRowRef}>
          {/* Chart */}
          <div className={`border border-zinc-800 bg-zinc-950 p-2 ${panelAnalysis && analysisOpen ? "flex-1 min-w-0" : "w-full"}`}>
            {candles.length === 0 ? (
              <div className="h-[480px] flex items-center justify-center text-zinc-600 text-xs">
                Sin datos OHLCV para {symbol} {timeframe}. {candlesError ?? "Corré backfill o esperá al próximo tick del engine."}
              </div>
            ) : (
              <CandlestickChart
                ref={chartRef}
                candles={candles}
                emas={emas}
                markers={markers}
                horizontalLines={horizontalLines}
                trendLines={trendLines}
                patternZones={patternZones}
                selectedZoneId={selectedZoneId}
                onZoneSelect={setSelectedZoneId}
                boxes={chartBoxes}
                labels={chartLabels}
                height={chartHeight}
              />
            )}
          </div>

          {/* Panel de análisis (lateral derecho) */}
          {panelAnalysis && analysisOpen && (
            <div className="w-[320px] flex-shrink-0 border border-l-0 border-zinc-800 bg-zinc-950 overflow-y-auto hidden lg:block" style={{ maxHeight: chartHeight + 36 }}>
              <AnalysisPanel analysis={panelAnalysis} live={liveStats} selectedId={selectedFindingId}
                onSelectFinding={(f) => setSelectedZoneId(selectedFindingId === f.id ? null : patternId(f.pattern!))}
                onSave={() => setSavedAnalyses((prev) => [panelAnalysis, ...prev].slice(0, 20))}
                onClose={() => setAnalysisOpen(false)} />
            </div>
          )}
        </div>

        {/* Tarjetas del botón Patrones */}
        {patternOverlayActive && (
          <PatternCards patterns={drawnPatterns} selectedId={selectedZoneId} onSelect={setSelectedZoneId}
            live={liveStats} inScope={inMeasuredScope(symbol, timeframe)} onHover={setHoverZoneId}
            onClear={() => { setPatternOverlay([]); setPatternOverlayActive(false); setSelectedZoneId(null); setHoverZoneId(null); }} />
        )}

        {/* Panel mobile: mismo contenido que el lateral */}
        {panelAnalysis && analysisOpen && (
          <div className="lg:hidden border border-zinc-800 bg-zinc-950 overflow-hidden">
            <AnalysisPanel analysis={panelAnalysis} live={liveStats} selectedId={selectedFindingId}
              onSelectFinding={(f) => setSelectedZoneId(selectedFindingId === f.id ? null : patternId(f.pattern!))}
              onClose={() => setAnalysisOpen(false)} />
          </div>
        )}

        </div>

        {/* Historial de análisis guardados */}
        {savedAnalyses.length > 0 && (
          <details className="border border-zinc-800 bg-zinc-950">
            <summary className="px-3 py-2 text-[10px] uppercase tracking-wider text-zinc-500 cursor-pointer hover:text-zinc-300">
              Análisis guardados ({savedAnalyses.length})
            </summary>
            <div className="border-t border-zinc-900 divide-y divide-zinc-900">
              {savedAnalyses.map((a, i) => (
                <div key={i} className="px-3 py-2 flex items-center justify-between text-[11px] hover:bg-zinc-900/50 cursor-pointer"
                  onClick={() => { setAnalysis(a); setAnalysisOpen(true); setSymbol(a.symbol); setTimeframe(a.timeframe); }}>
                  <div className="flex items-center gap-3">
                    <span className={`font-medium ${VERDICT_TEXT[a.verdict]}`}>{a.headline}</span>
                    <span className="text-zinc-300">{a.symbol}</span>
                    <span className="text-zinc-600">{a.timeframe}</span>
                    <span className="text-zinc-500">{a.findings.length} en el gráfico</span>
                  </div>
                  <span className="text-zinc-600 tabular-nums">{new Date(a.timestamp).toLocaleTimeString()}</span>
                </div>
              ))}
            </div>
          </details>
        )}

        {/* Volume Profile panel */}
        {showVolProfile && volProfile.length > 0 && (
          <div className="border border-zinc-800 bg-zinc-950 p-3">
            <div className="text-[10px] uppercase tracking-wider text-zinc-500 mb-2">Volume Profile</div>
            <div className="flex items-end gap-px h-20">
              {volProfile.map((bar, i) => {
                const maxPct = Math.max(...volProfile.map((b) => b.pct));
                const h = maxPct > 0 ? (bar.pct / maxPct) * 100 : 0;
                return (
                  <div key={i} className="flex-1 flex flex-col items-center justify-end" title={`$${bar.priceLevel.toFixed(2)} · ${bar.pct.toFixed(1)}%`}>
                    <div
                      className={`w-full ${bar.isPOC ? "bg-amber-400" : "bg-zinc-600"}`}
                      style={{ height: `${h}%`, minHeight: bar.pct > 0 ? "1px" : 0 }}
                    />
                  </div>
                );
              })}
            </div>
            <div className="flex justify-between text-[9px] text-zinc-600 mt-1">
              <span>${volProfile[0]?.priceLevel.toFixed(2)}</span>
              <span className="text-amber-400">POC ${volProfile.find((b) => b.isPOC)?.priceLevel.toFixed(2)}</span>
              <span>${volProfile[volProfile.length - 1]?.priceLevel.toFixed(2)}</span>
            </div>
          </div>
        )}

        {/* Info extras */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <InfoBox title="Posición activa">
            {positions.length === 0 ? (
              <div className="text-zinc-600 text-xs">Sin posición en {symbol}</div>
            ) : (
              positions.map((p) => (
                <div key={p.pool} className="text-xs text-zinc-300">
                  <span className="text-zinc-500">[{p.pool}]</span> entry ${p.entry_price.toFixed(2)} ·{" "}
                  <span className="text-red-400">stop ${p.stop_price.toFixed(2)}</span> ·{" "}
                  <span className="text-emerald-400">target ${p.target_price.toFixed(2)}</span>
                </div>
              ))
            )}
          </InfoBox>

          <InfoBox title={`Últimos trades (${trades.length})`}>
            {trades.length === 0 ? (
              <div className="text-zinc-600 text-xs">Sin trades cerrados</div>
            ) : (
              <div className="space-y-1">
                {trades.slice(0, 3).map((t, i) => (
                  <div key={i} className="text-[11px] flex justify-between">
                    <span className="text-zinc-400">{t.exit_reason}</span>
                    <span className={t.pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"}>
                      {formatUsd(t.pnl_usd)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </InfoBox>

          <InfoBox title={`Señales recientes (${signals.length})`}>
            {signals.length === 0 ? (
              <div className="text-zinc-600 text-xs">Sin señales</div>
            ) : (
              <div className="space-y-1">
                {signals.slice(0, 3).map((s, i) => (
                  <div key={i} className="text-[11px] flex justify-between">
                    <span className="text-zinc-400">{s.strategy_name}</span>
                    <span className="text-zinc-300">${s.entry_price?.toFixed(2)}</span>
                  </div>
                ))}
              </div>
            )}
          </InfoBox>
        </div>
      </div>
    </Shell>
  );
}

function Toggle({ label, active, onToggle, color }: { label: string; active: boolean; onToggle: () => void; color: string }) {
  return (
    <button onClick={onToggle}
      className={`flex items-center gap-1.5 border px-2 py-1 uppercase tracking-wider transition-colors ${
        active ? "border-zinc-700 text-zinc-200 bg-zinc-900" : "border-zinc-900 text-zinc-600 hover:text-zinc-300"
      }`}>
      <span className="w-2 h-2" style={{ background: active ? color : "#52525b" }} />
      {label}
    </button>
  );
}

function InfoBox({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="border border-zinc-800 bg-zinc-950 p-3">
      <div className="text-[10px] uppercase tracking-wider text-zinc-500 mb-2">{title}</div>
      {children}
    </div>
  );
}

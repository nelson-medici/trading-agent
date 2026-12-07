"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import SymbolLink from "@/components/SymbolLink";
import { createClient } from "@/lib/supabase";
import { formatUsd, formatPct } from "@/lib/utils";
import { POOL_INITIAL_USD, POOL_ORDER, POOL_LABEL } from "@/lib/nav";
import { fetchAllRows, poolCapital, poolPnl, type CapitalEvent } from "@/lib/capital";
import {
  Wallet, Gauge, TrendingUp, DollarSign,
  Layers, Brain, Timer, Bell, History,
  CandlestickChart, ArrowRight, AlertOctagon,
  AlertTriangle, ChevronRight, Target, Info, X, Zap,
} from "lucide-react";

/* ------------------------------------------------------------------ */
/* Types                                                               */
/* ------------------------------------------------------------------ */

interface Summary {
  current_equity: number | null;
  hwm: number | null;
  current_dd: number | null;
  total_invested: number | null;
  total_gain: number | null;
  total_gain_pct: number | null;
  open_positions: number | null;
  candidates: number | null;
  watchlist_count: number | null;
  kill_active: boolean | null;
  unacked_alerts: number | null;
  engine_status: string | null;
  engine_last_heartbeat: string | null;
}

interface Score {
  symbol: string;
  score_total: number;
  state: string;
  passes_high_confidence: boolean | null;
  ts: string;
}

interface Position {
  symbol: string;
  size_units: number;
  entry_price: number;
  current_price: number | null;
  unrealized_pnl_usd: number | null;
  unrealized_pnl_pct: number | null;
  pool: string | null;
}

interface RecentTrade {
  symbol: string;
  pnl_usd: number;
  exit_reason: string;
  exit_at: string;
  pool: string | null;
}

interface ScalperSession {
  id: string;
  symbol: string;
  status: string;
  realized_pnl_usd: number;
  trades_count: number;
  wins: number;
  losses: number;
  duration_min: number;
  started_at: string | null;
  ended_at: string | null;
  auto: boolean;
}

interface RadarSignal {
  symbol: string;
  score: number;
  note: string | null;
  consecutive_hits: number | null;
}

interface AlertSummary {
  total: number;
  critical: number;
  warn: number;
  info: number;
}

interface Effectiveness {
  total_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  total_pnl: number;
  avg_pnl: number;
  avg_win: number;
  avg_loss: number;
  reward_risk_ratio: number | null;
  profit_factor: number | null;
  expected_value: number;
  avg_hold_h: number;
  max_loss_streak: number;
}

interface HitRate {
  n_emitted: number;
  n_resolved: number;
  correct: number;
  wrong: number;
  partial: number;
  no_data: number;
  pending: number;
  neutral_excluded: number;
  hit_rate: number | null;
  hit_rate_decisive: number | null;
  wilson_lo: number | null;
  wilson_hi: number | null;
}

const HIT_RATE_TARGET = 0.9;

interface PoolSnapshot {
  pool: string;
  total_equity_usd: number;
  cash_usd: number;
  positions_value_usd: number;
  drawdown_from_hwm_pct: number | null;
  ts: string;
}

interface PoolTrade {
  pool: string | null;
  pnl_usd: number;
  exit_at: string;
}

interface PoolRow {
  pool: string;
  label: string;
  status: "activo" | "pausado" | "shadow" | "sin config";
  statusNote: string;
  equity: number;
  pnl: number;
  pnlPct: number;
  dd: number;
  cash: number;
  positions: number;
  n30: number;
  wins30: number;
  winRate: number | null;
  ev: number | null;
  pf: number | null;
  pnl30: number;
}

interface ExitBreakdown {
  exit_reason: string;
  trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  total_pnl: number;
  avg_pnl: number;
}

/* ------------------------------------------------------------------ */
/* Component                                                           */
/* ------------------------------------------------------------------ */

export default function OverviewView() {
  const supabase = createClient();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [scores, setScores] = useState<Score[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [recentTrades, setRecentTrades] = useState<RecentTrade[]>([]);
  const [scalperSessions, setScalperSessions] = useState<ScalperSession[]>([]);
  const [alertSummary, setAlertSummary] = useState<AlertSummary>({ total: 0, critical: 0, warn: 0, info: 0 });
  const [effectiveness, setEffectiveness] = useState<Effectiveness | null>(null);
  const [exitBreakdown, setExitBreakdown] = useState<ExitBreakdown[]>([]);
  const [diagOpen, setDiagOpen] = useState(false);
  const [savingsBalance, setSavingsBalance] = useState<number>(0);
  const [radarSignals, setRadarSignals] = useState<RadarSignal[]>([]);
  const [poolRows, setPoolRows] = useState<PoolRow[]>([]);
  const [hitRate, setHitRate] = useState<HitRate | null>(null);
  const [hitRateError, setHitRateError] = useState(false);

  const [marketPulse, setMarketPulse] = useState<{ fg: number; fear: number; greed: number; fgLabel: string; regime: string; btc_rsi: number; eth_rsi: number; btc_above_200: boolean; btc_adx: number } | null>(null);

  useEffect(() => {
    async function load() {
      const since30 = new Date(Date.now() - 30 * 24 * 3600_000).toISOString();
            // Paginados: PostgREST corta en 1000 filas y Savings acumula una fila por transferencia
      const capEventsPromise = fetchAllRows<CapitalEvent>((a, b) =>
        supabase.from("capital_events").select("pool, event_type, amount_usd, notes").order("id").range(a, b))
        .catch(() => null);
      const savingsEventsPromise = fetchAllRows<{ event_type: string; amount_usd: number }>((a, b) =>
        supabase.from("capital_events").select("event_type, amount_usd").eq("pool", "savings").order("id").range(a, b))
        .catch(() => null);
      const [summaryRes, scoresRes, posRes, tradesRes, scalperRes, alertsRes, effRes, exitRes, marketRes, radarRes, snapRes, trades30Res, poolCfgRes, fgRes, capEvents, savingsEvents] = await Promise.all([
        supabase.from("v_dashboard_summary").select("*").single(),
        supabase.from("scores").select("symbol, score_total, state, passes_high_confidence, ts").order("ts", { ascending: false }).limit(30),
        supabase.from("positions").select("symbol, size_units, entry_price, current_price, unrealized_pnl_usd, unrealized_pnl_pct, pool"),
        supabase.from("trades").select("symbol, pnl_usd, exit_reason, exit_at, pool").order("exit_at", { ascending: false }).limit(10),
        supabase.from("scalper_sessions").select("*").in("status", ["active", "requested"]).order("requested_at", { ascending: false }).limit(10),
        supabase.from("alerts").select("id, level, acknowledged").eq("acknowledged", false),
        supabase.from("v_effectiveness_summary").select("*").maybeSingle(),
        supabase.from("v_effectiveness_by_exit_reason").select("*"),
        supabase.from("features").select("symbol, fear_greed, rsi, regime, adx, price_above_sma200, volatility_regime").in("symbol", ["BTC/USDT", "ETH/USDT"]).order("ts", { ascending: false }).limit(2),
        supabase.from("scalper_scan").select("symbol, score, note, consecutive_hits").gte("score", 25).order("score", { ascending: false }).limit(4),
        supabase.from("equity_snapshots").select("pool, total_equity_usd, cash_usd, positions_value_usd, drawdown_from_hwm_pct, ts").order("ts", { ascending: false }).limit(60),
        supabase.from("trades").select("pool, pnl_usd, exit_at").gte("exit_at", since30).limit(2000),
        supabase.from("config").select("key, value").in("key", ["pools.core", "pools.tactical", "pools.equities", "scalper.auto_start", "strategies.equities_intraday"]),
        supabase.from("market_context").select("indicator, data, created_at").eq("indicator", "fear_greed").order("created_at", { ascending: false }).limit(1),
        capEventsPromise,
        savingsEventsPromise,
      ]);

      try {
        const hrRes = await supabase.from("v_hit_rate_kpi").select("*").eq("window", "30d").eq("source", "all").maybeSingle();
        if (hrRes.error) { setHitRateError(true); }
        else { setHitRateError(false); setHitRate((hrRes.data as HitRate | null) ?? null); }
      } catch { setHitRateError(true); }

      if (summaryRes.data) setSummary(summaryRes.data as Summary);

      if (scoresRes.data) {
        const seen = new Set<string>();
        const unique: Score[] = [];
        for (const s of scoresRes.data as Score[]) {
          if (!seen.has(s.symbol)) { seen.add(s.symbol); unique.push(s); }
        }
        setScores(unique);
      }

      if (posRes.data) setPositions(posRes.data as Position[]);
      if (tradesRes.data) setRecentTrades(tradesRes.data as RecentTrade[]);
      if (scalperRes.data) setScalperSessions(scalperRes.data as ScalperSession[]);
      else setScalperSessions([]);

      if (alertsRes.data) {
        const list = alertsRes.data as { id: string; level: string; acknowledged: boolean }[];
        setAlertSummary({
          total: list.length,
          critical: list.filter((a) => a.level === "critical").length,
          warn: list.filter((a) => a.level === "warn").length,
          info: list.filter((a) => a.level === "info").length,
        });
      }
      if (effRes.data) setEffectiveness(effRes.data as Effectiveness);
      if (exitRes.data) setExitBreakdown(exitRes.data as ExitBreakdown[]);
      if (savingsEvents) {
        const bal = savingsEvents.reduce((acc, e) => acc + (e.event_type === "deposit" ? Number(e.amount_usd) : -Number(e.amount_usd)), 0);
        setSavingsBalance(bal);
      }
      if (radarRes.data) setRadarSignals(radarRes.data as RadarSignal[]);

      // ── Fila por vertical: nunca mezclar pools en una sola métrica ──
      {
        const latest = new Map<string, PoolSnapshot>();
        for (const sn of ((snapRes.data ?? []) as PoolSnapshot[])) if (!latest.has(sn.pool)) latest.set(sn.pool, sn);
        const cfg = new Map<string, any>();
        for (const c of ((poolCfgRes.data ?? []) as { key: string; value: any }[])) cfg.set(c.key, c.value);
        const t30 = (trades30Res.data ?? []) as PoolTrade[];
        const pos = (posRes.data ?? []) as Position[];
        const rows: PoolRow[] = [];
        for (const pool of POOL_ORDER) {
          const sn = latest.get(pool);
          if (!sn) continue;
          const equity = Number(sn.total_equity_usd);
          const { pnl, pnlPct } = capEvents
            ? poolPnl(pool, equity, poolCapital(capEvents, pool), POOL_INITIAL_USD[pool] ?? 100)
            : { pnl: equity - (POOL_INITIAL_USD[pool] ?? 100), pnlPct: equity / (POOL_INITIAL_USD[pool] ?? 100) - 1 };
          const tr = t30.filter((t) => t.pool === pool);
          const wins = tr.filter((t) => Number(t.pnl_usd) > 0);
          const losses = tr.filter((t) => Number(t.pnl_usd) <= 0);
          const gw = wins.reduce((a, t) => a + Number(t.pnl_usd), 0);
          const gl = Math.abs(losses.reduce((a, t) => a + Number(t.pnl_usd), 0));
          let status: PoolRow["status"] = "sin config", note = "";
          if (pool === "scalper") {
            const auto = cfg.get("scalper.auto_start");
            status = auto?.enabled === false ? "pausado" : "activo";
            note = auto?.enabled === false ? "auto-start apagado · operar manual disponible" : "auto-start encendido";
          } else {
            const pc = cfg.get(`pools.${pool}`);
            if (pc) { status = pc.enabled ? "activo" : "pausado"; note = pc.enabled ? `${(pc.universe ?? []).length} activos · ${pc.timeframe ?? "1h"}` : "pool deshabilitado"; }
            if (pool === "equities") {
              const intr = cfg.get("strategies.equities_intraday");
              if (intr?.enabled && intr?.shadow) note += " · apertura NY en shadow";
            }
          }
          rows.push({
            pool, label: POOL_LABEL[pool] ?? pool, status, statusNote: note,
            equity, pnl, pnlPct,
            dd: Number(sn.drawdown_from_hwm_pct ?? 0), cash: Number(sn.cash_usd),
            positions: pos.filter((p) => p.pool === pool).length,
            n30: tr.length, wins30: wins.length,
            winRate: tr.length > 0 ? wins.length / tr.length : null,
            ev: tr.length > 0 ? tr.reduce((a, t) => a + Number(t.pnl_usd), 0) / tr.length : null,
            pf: gl > 0 ? gw / gl : (gw > 0 ? Infinity : null),
            pnl30: tr.reduce((a, t) => a + Number(t.pnl_usd), 0),
          });
        }
        setPoolRows(rows);
      }

      if (marketRes.data && marketRes.data.length > 0) {
        const btc = (marketRes.data as any[]).find((r: any) => r.symbol === "BTC/USDT");
        const eth = (marketRes.data as any[]).find((r: any) => r.symbol === "ETH/USDT");
        // Escala dual Fear/Greed desde market_context (preferido) o features (fallback)
        let fear = 0, greed = 0, fgLabel = "Neutral", fgClassic = 50;
        const fgEntry = fgRes?.data?.[0]?.data as any;
        if (fgEntry) {
          fear = fgEntry.fear ?? 0;
          greed = fgEntry.greed ?? 0;
          fgLabel = fgEntry.label ?? "Neutral";
          fgClassic = fgEntry.classic_value ?? 50;
        } else if (btc) {
          fgClassic = Number(btc.fear_greed ?? 50);
          if (fgClassic <= 50) { fear = 100 - (fgClassic * 2); greed = 0; }
          else { fear = 0; greed = (fgClassic - 50) * 2; }
          fgLabel = fear >= 80 ? "Miedo extremo" : fear >= 50 ? "Miedo" : fear > 0 ? "Cautela" :
                    greed >= 80 ? "Codicia extrema" : greed >= 50 ? "Codicia" : greed > 0 ? "Optimismo" : "Neutral";
        }
        if (btc) setMarketPulse({
          fg: fgClassic,
          fear, greed, fgLabel,
          regime: btc.regime ?? "neutral",
          btc_rsi: Number(btc.rsi ?? 50),
          eth_rsi: Number(eth?.rsi ?? 50),
          btc_above_200: !!btc.price_above_sma200,
          btc_adx: Number(btc.adx ?? 20),
        });
      }
    }

    load();
    const iv = setInterval(() => { if (!document.hidden) load(); }, 15000);
    return () => clearInterval(iv);
  }, [supabase]);

  if (!summary) {
    return <div className="text-zinc-500 text-xs">cargando...</div>;
  }

  /* ---- derived ---- */
  const topScores = scores.slice(0, 5);
  const topPositions = positions.slice(0, 4);
  const totalUnrealPnl = positions.reduce((s, p) => s + (p.unrealized_pnl_usd ?? 0), 0);
  const tradeWins = recentTrades.filter((t) => t.pnl_usd > 0).length;

  return (
    <div className="space-y-5">

      {/* Kill switch banner */}
      {summary.kill_active && (
        <Link href="/control"
          className="border border-red-800 bg-red-950/20 p-3 text-xs flex items-center justify-between group hover:border-red-600 transition-colors">
          <div>
            <div className="text-red-300 uppercase tracking-wider text-[10px] mb-0.5">Kill switch ACTIVO</div>
            <div className="text-zinc-400">Sistema pausado. Revisá Control para reanudar.</div>
          </div>
          <ArrowRight className="w-4 h-4 text-red-400 group-hover:translate-x-0.5 transition-transform" />
        </Link>
      )}

      {/* KPIs principales */}
      <div className="grid grid-cols-2 lg:grid-cols-6 gap-3">
        <KpiCard label="Equity" value={summary.current_equity != null ? formatUsd(summary.current_equity) : "—"}
          sub={`HWM ${summary.hwm != null ? formatUsd(summary.hwm) : "—"}`} icon={Wallet} tone="accent" />
        <KpiCard label="Inversión" value={summary.total_invested != null ? formatUsd(summary.total_invested) : "—"}
          icon={DollarSign} />
        <KpiCard label="Ganancia"
          value={summary.total_gain != null ? formatUsd(summary.total_gain) : "—"}
          sub={summary.total_gain_pct != null ? `${(summary.total_gain_pct * 100).toFixed(2)}%` : undefined}
          tone={(summary.total_gain ?? 0) > 0 ? "success" : (summary.total_gain ?? 0) < 0 ? "danger" : "neutral"}
          icon={TrendingUp} />
        <KpiCard label="Ahorro retirable" value={formatUsd(savingsBalance)}
          sub="30% de ganancias"
          tone={savingsBalance > 0 ? "success" : "neutral"} icon={Wallet} />
        <KpiCard label="Drawdown" value={summary.current_dd != null ? formatPct(summary.current_dd) : "—"}
          tone={summary.current_dd && summary.current_dd > 0.08 ? "warn" : "neutral"} icon={Gauge} />
        {/* % de acierto del sistema (calculado en SQL: v_hit_rate_kpi) */}
        <HitRateCard hr={hitRate} error={hitRateError} />
      </div>

      {/* MERCADO — indicador de régimen */}
      {marketPulse && (
        <div className={`border p-3 flex items-center gap-4 flex-wrap ${
          marketPulse.regime === "risk_off" ? "border-red-900/50 bg-red-950/10" :
          marketPulse.regime === "risk_on" ? "border-emerald-900/50 bg-emerald-950/10" :
          "border-zinc-800 bg-zinc-950"
        }`}>
          {/* Fear & Greed — escala dual */}
          <div className="flex items-center gap-2 min-w-[140px]">
            <div className="flex flex-col items-center gap-0.5">
              {marketPulse.fear > 0 ? (
                <div className={`text-2xl font-light tabular-nums ${
                  marketPulse.fear >= 80 ? "text-red-400" :
                  marketPulse.fear >= 50 ? "text-red-400/80" :
                  "text-amber-400"
                }`}>{marketPulse.fear}</div>
              ) : marketPulse.greed > 0 ? (
                <div className={`text-2xl font-light tabular-nums ${
                  marketPulse.greed >= 80 ? "text-emerald-300" :
                  marketPulse.greed >= 50 ? "text-emerald-400" :
                  "text-emerald-400/80"
                }`}>{marketPulse.greed}</div>
              ) : (
                <div className="text-2xl font-light tabular-nums text-zinc-500">0</div>
              )}
            </div>
            <div className="flex flex-col gap-1">
              <div className="text-[10px] uppercase tracking-wider text-zinc-500">Sentimiento</div>
              <div className={`text-[11px] font-medium ${
                marketPulse.fear >= 80 ? "text-red-400" :
                marketPulse.fear >= 50 ? "text-red-400/80" :
                marketPulse.fear > 0 ? "text-amber-400" :
                marketPulse.greed >= 50 ? "text-emerald-400" :
                marketPulse.greed > 0 ? "text-emerald-400/80" :
                "text-zinc-500"
              }`}>{marketPulse.fgLabel}</div>
              {/* Barra dual */}
              <div className="flex gap-0.5 h-1 w-20">
                <div className="bg-red-500/30 flex-1 rounded-l overflow-hidden">
                  <div className="h-full bg-red-500 rounded-l" style={{ width: `${marketPulse.fear}%` }} />
                </div>
                <div className="bg-emerald-500/30 flex-1 rounded-r overflow-hidden flex justify-end">
                  <div className="h-full bg-emerald-500 rounded-r" style={{ width: `${marketPulse.greed}%` }} />
                </div>
              </div>
            </div>
          </div>

          <div className="w-px h-8 bg-zinc-800 hidden md:block" />

          {/* Regime */}
          <div className="flex items-center gap-1.5">
            <span className={`w-2 h-2 rounded-full ${
              marketPulse.regime === "risk_off" ? "bg-red-400" :
              marketPulse.regime === "risk_on" ? "bg-emerald-400" :
              "bg-zinc-500"
            }`} />
            <div>
              <div className="text-[10px] uppercase tracking-wider text-zinc-500">Régimen</div>
              <div className={`text-[11px] font-medium ${
                marketPulse.regime === "risk_off" ? "text-red-400" :
                marketPulse.regime === "risk_on" ? "text-emerald-400" :
                "text-zinc-400"
              }`}>
                {marketPulse.regime === "risk_off" ? "Risk Off — Priorizar SHORTs y cash" :
                 marketPulse.regime === "risk_on" ? "Risk On — Buscar LONGs" :
                 "Neutral — Operar selectivamente"}
              </div>
            </div>
          </div>

          <div className="w-px h-8 bg-zinc-800 hidden md:block" />

          {/* Quick indicators */}
          <div className="flex items-center gap-3 text-[11px]">
            <span className="text-zinc-500">BTC RSI <span className={marketPulse.btc_rsi < 30 ? "text-red-400" : marketPulse.btc_rsi > 70 ? "text-emerald-400" : "text-zinc-300"}>{marketPulse.btc_rsi.toFixed(0)}</span></span>
            <span className="text-zinc-500">ETH RSI <span className={marketPulse.eth_rsi < 30 ? "text-red-400" : marketPulse.eth_rsi > 70 ? "text-emerald-400" : "text-zinc-300"}>{marketPulse.eth_rsi.toFixed(0)}</span></span>
            <span className="text-zinc-500">ADX <span className={marketPulse.btc_adx > 25 ? "text-zinc-200" : "text-zinc-500"}>{marketPulse.btc_adx.toFixed(0)}</span></span>
            <span className={marketPulse.btc_above_200 ? "text-emerald-400" : "text-red-400"}>
              {marketPulse.btc_above_200 ? "▲ SMA200" : "▼ SMA200"}
            </span>
          </div>
        </div>
      )}

      {/* POR VERTICAL — cada pool con sus propios números; no se promedian entre sí */}
      {poolRows.length > 0 && (
        <section className="border border-zinc-800 bg-zinc-950">
          <div className="px-3 py-2 border-b border-zinc-900 flex items-center justify-between">
            <span className="text-[10px] uppercase tracking-[0.12em] text-zinc-400 font-medium">Por vertical</span>
            <span className="text-[9px] text-zinc-600">PnL desde capital inicial · rendimiento últimos 30 días · n = trades cerrados</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-[9px] uppercase tracking-wider text-zinc-600">
                <tr>
                  <th className="text-left px-3 py-1.5">Vertical</th>
                  <th className="text-left px-3 py-1.5">Estado</th>
                  <th className="text-right px-3 py-1.5">Equity</th>
                  <th className="text-right px-3 py-1.5">PnL</th>
                  <th className="text-right px-3 py-1.5">DD</th>
                  <th className="text-right px-3 py-1.5">Cash</th>
                  <th className="text-right px-3 py-1.5">Abiertas</th>
                  <th className="text-right px-3 py-1.5">30d</th>
                  <th className="text-right px-3 py-1.5">Win rate</th>
                  <th className="text-right px-3 py-1.5">EV/trade</th>
                  <th className="text-right px-3 py-1.5">PF</th>
                </tr>
              </thead>
              <tbody>
                {poolRows.map((r) => (
                  <tr key={r.pool} className="border-t border-zinc-900 hover:bg-zinc-900/40">
                    <td className="px-3 py-2">
                      <Link href={`/portfolio?pool=${r.pool}`} className="text-zinc-100 font-medium hover:text-lime-400">{r.label}</Link>
                    </td>
                    <td className="px-3 py-2">
                      <span className={`text-[9px] uppercase tracking-wider px-1.5 py-0.5 border ${
                        r.status === "activo" ? "border-lime-800 text-lime-400" :
                        r.status === "pausado" ? "border-amber-800 text-amber-400" :
                        r.status === "shadow" ? "border-violet-800 text-violet-300" : "border-zinc-800 text-zinc-500"}`}>{r.status}</span>
                      {r.statusNote && <div className="text-[9px] text-zinc-600 mt-0.5">{r.statusNote}</div>}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-zinc-100">{formatUsd(r.equity)}</td>
                    <td className={`px-3 py-2 text-right tabular-nums ${r.pnl > 0 ? "text-emerald-400" : r.pnl < 0 ? "text-red-400" : "text-zinc-400"}`}>
                      <div>{r.pnl >= 0 ? "+" : ""}{formatUsd(r.pnl)}</div>
                      <div className="text-[9px] opacity-70">{(r.pnlPct * 100).toFixed(1)}%</div>
                    </td>
                    <td className={`px-3 py-2 text-right tabular-nums ${r.dd > 0.08 ? "text-amber-400" : "text-zinc-400"}`}>{(r.dd * 100).toFixed(1)}%</td>
                    <td className="px-3 py-2 text-right tabular-nums text-zinc-400">{formatUsd(r.cash)}</td>
                    <td className="px-3 py-2 text-right tabular-nums text-zinc-300">{r.positions}</td>
                    <td className="px-3 py-2 text-right tabular-nums text-zinc-400">
                      <div>{r.n30} <span className="text-zinc-600">t</span></div>
                      <div className={`text-[9px] ${r.pnl30 > 0 ? "text-emerald-400" : r.pnl30 < 0 ? "text-red-400" : "text-zinc-600"}`}>{r.n30 > 0 ? formatUsd(r.pnl30) : ""}</div>
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {r.winRate == null ? <span className="text-zinc-600">—</span> : (
                        <span className={r.winRate >= 0.5 ? "text-emerald-400" : r.winRate >= 0.35 ? "text-amber-400" : "text-red-400"}>
                          {(r.winRate * 100).toFixed(0)}% <span className="text-zinc-600 text-[9px]">({r.wins30}/{r.n30})</span>
                        </span>
                      )}
                    </td>
                    <td className={`px-3 py-2 text-right tabular-nums ${r.ev == null ? "text-zinc-600" : r.ev >= 0 ? "text-emerald-400" : "text-red-400"}`}>{r.ev == null ? "—" : formatUsd(r.ev)}</td>
                    <td className={`px-3 py-2 text-right tabular-nums ${r.pf == null ? "text-zinc-600" : r.pf >= 1 ? "text-emerald-400" : "text-red-400"}`}>{r.pf == null ? "—" : r.pf === Infinity ? "∞" : r.pf.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="px-3 py-1.5 text-[9px] text-zinc-600 border-t border-zinc-900">
            Con n &lt; 30 el win rate es preliminar: no alcanza para distinguir ventaja de azar. Las decisiones en shadow no cuentan acá. Detalle por estrategia en <Link href="/evidence" className="text-lime-400 hover:underline">Evidencia</Link>.
          </div>
        </section>
      )}

      {/* Tarjetas navegables — fila 1: Portfolio, Scalper, Alertas */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">

        {/* PORTAFOLIO */}
        <NavCard href="/portfolio" title="Portafolio" icon={Layers}
          badge={positions.length > 0 ? `${positions.length} abiertas` : undefined}>
          {positions.length === 0 ? (
            <div className="text-[11px] text-zinc-600">Sin posiciones abiertas.</div>
          ) : (
            <div className="space-y-1.5">
              {topPositions.map((p) => {
                const pnlPos = (p.unrealized_pnl_usd ?? 0) >= 0;
                return (
                  <div key={p.symbol} className="flex items-center text-xs">
                    <span className="text-zinc-200 font-medium flex-[3] min-w-0 truncate"><SymbolLink symbol={p.symbol} /></span>
                    {p.pool && <span className="text-[10px] text-zinc-600 uppercase flex-[2] text-center">{p.pool}</span>}
                    <span className={`tabular-nums font-medium flex-[2] text-right ${pnlPos ? "text-emerald-400" : "text-red-400"}`}>
                      {formatUsd(p.unrealized_pnl_usd ?? 0)}
                    </span>
                  </div>
                );
              })}
              {positions.length > 4 && (
                <div className="text-[10px] text-zinc-600">+{positions.length - 4} más</div>
              )}
              <div className="pt-1 border-t border-zinc-900 flex justify-between text-[10px]">
                <span className="text-zinc-500">PnL no realizado</span>
                <span className={`tabular-nums ${totalUnrealPnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                  {formatUsd(totalUnrealPnl)}
                </span>
              </div>
            </div>
          )}
        </NavCard>

        {/* SCALPER — compact table of active sessions */}
        <NavCard href="/scalper" title="Scalper" icon={Timer}
          badge={scalperSessions.length > 0 ? `${scalperSessions.length} activa${scalperSessions.length > 1 ? "s" : ""}` : undefined}
          badgeTone={scalperSessions.some(s => s.status === "active") ? "success" : "warn"}>
          {scalperSessions.length > 0 ? (
            <div className="space-y-1.5">
              {scalperSessions.slice(0, 6).map((s) => {
                const pnl = s.realized_pnl_usd;
                return (
                  <div key={s.id} className="flex items-center text-xs">
                    <span className={`text-[10px] shrink-0 w-5 ${s.auto ? "text-violet-400" : "text-zinc-600"}`} title={s.auto ? "Auto" : "Manual"}>
                      {s.auto ? "⚡" : "▸"}
                    </span>
                    <span className="text-zinc-100 font-medium flex-[2] min-w-0 truncate"><SymbolLink symbol={s.symbol} label={s.symbol.replace("/USDT", "")} /></span>
                    <span className="text-zinc-500 tabular-nums flex-1 text-center">{s.trades_count}t</span>
                    <span className="text-zinc-500 tabular-nums flex-[2] text-center">{s.wins}W/{s.losses}L</span>
                    <span className={`tabular-nums flex-[2] text-right font-medium ${pnl > 0 ? "text-emerald-400" : pnl < 0 ? "text-red-400" : "text-zinc-600"}`}>
                      {pnl === 0 ? "—" : formatUsd(pnl)}
                    </span>
                    <Link href={`/scalper?session=${s.id}`} onClick={(e) => e.stopPropagation()}
                      className="text-[10px] text-lime-400 hover:underline shrink-0 ml-2">ver</Link>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="text-xs text-zinc-600">Sin sesión activa</div>
          )}
        </NavCard>

        {/* ÚLTIMOS 10 TRADES — W/L visual */}
        <NavCard href="/history" title="Últimos trades" icon={History}>
          {recentTrades.length === 0 ? (
            <div className="text-xs text-zinc-600">Sin trades recientes.</div>
          ) : (
            <div className="space-y-2">
              <div className="flex items-center gap-0.5">
                {recentTrades.slice(0, 10).map((t, i) => (
                  <div key={i} className={`flex-1 h-6 flex items-center justify-center text-[10px] font-bold ${
                    t.pnl_usd > 0 ? "bg-emerald-500/20 text-emerald-400" : "bg-red-500/20 text-red-400"
                  }`} title={`${t.symbol} ${formatUsd(t.pnl_usd)}`}>
                    {t.pnl_usd > 0 ? "W" : "L"}
                  </div>
                ))}
              </div>
              {(() => {
                const w = recentTrades.filter(t => t.pnl_usd > 0).length;
                const l = recentTrades.filter(t => t.pnl_usd <= 0).length;
                const wr = recentTrades.length > 0 ? (w / recentTrades.length * 100) : 0;
                const totalPnl = recentTrades.reduce((s, t) => s + t.pnl_usd, 0);
                return (
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-zinc-400">
                      {w}W / {l}L — <span className={`font-medium ${wr >= 50 ? "text-emerald-400" : wr >= 30 ? "text-amber-400" : "text-red-400"}`}>{wr.toFixed(0)}%</span>
                    </span>
                    <span className={`tabular-nums font-medium ${totalPnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                      {formatUsd(totalPnl)}
                    </span>
                  </div>
                );
              })()}
            </div>
          )}
        </NavCard>

      </div>

      {/* Tarjetas navegables — fila 2: Decisiones, Histórico, Charts */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">

        {/* DECISIONES (scoring) */}
        <NavCard href="/decisions" title="Decisiones" icon={Brain}
          badge={`${summary.candidates ?? 0} candidatos`}>
          {topScores.length === 0 ? (
            <div className="text-[11px] text-zinc-600">Sin scores. Esperando ciclo del engine.</div>
          ) : (
            <div className="space-y-1.5">
              {topScores.map((s) => (
                <div key={s.symbol} className="flex items-center text-xs">
                  <span className="text-zinc-200 font-medium flex-[3] min-w-0 truncate"><SymbolLink symbol={s.symbol} /></span>
                  <span className="flex-[2] text-center"><StateBadge state={s.state} /></span>
                  <span className={`tabular-nums font-medium flex-1 text-right ${scoreColor(s.score_total)}`}>
                    {s.score_total.toFixed(1)}
                  </span>
                </div>
              ))}
              {scores.length > 5 && (
                <div className="text-[10px] text-zinc-600">+{scores.length - 5} más</div>
              )}
            </div>
          )}
        </NavCard>

        {/* HISTÓRICO — últimos 5 */}
        <NavCard href="/history" title="Histórico" icon={History}
          badge={recentTrades.length > 0 ? `últimos 5` : undefined}>
          {recentTrades.length === 0 ? (
            <div className="text-[11px] text-zinc-600">Sin trades cerrados aún.</div>
          ) : (
            <div className="space-y-1.5">
              {recentTrades.slice(0, 5).map((t, i) => (
                <div key={i} className="flex items-center text-xs">
                  <span className={`w-5 h-5 shrink-0 flex items-center justify-center text-[10px] font-bold rounded-sm ${
                    t.pnl_usd > 0 ? "bg-emerald-500/20 text-emerald-400" : "bg-red-500/20 text-red-400"
                  }`}>{t.pnl_usd > 0 ? "W" : "L"}</span>
                  <span className="text-zinc-200 font-medium flex-[2] min-w-0 truncate ml-2"><SymbolLink symbol={t.symbol} label={t.symbol.replace("/USDT", "")} /></span>
                  <span className="text-[10px] text-zinc-600 uppercase flex-[3] text-center">{t.exit_reason}</span>
                  <span className={`tabular-nums font-medium flex-[2] text-right ${t.pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                    {formatUsd(t.pnl_usd)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </NavCard>

        {/* TOP SCALPER SIGNALS */}
        <NavCard href="/scalper" title="Movimiento probable (4h)" icon={Zap}>
          {radarSignals.length === 0 ? (
            <div className="text-xs text-zinc-600">Mercado tranquilo: ningún activo con probabilidad alta de movimiento.</div>
          ) : (
            <div className="space-y-1.5">
              {radarSignals.map((r) => {
                const isActive = scalperSessions.some(s => s.symbol === r.symbol);
                const sc = Number(r.score);
                return (
                  <div key={r.symbol} className="flex items-center text-xs">
                    <span className="text-zinc-100 font-medium flex-[3] min-w-0 truncate"><SymbolLink symbol={r.symbol} label={r.symbol.replace("/USDT", "")} /></span>
                    <span className={`tabular-nums font-medium flex-1 text-center ${sc >= 45 ? "text-lime-400" : sc >= 30 ? "text-amber-400" : "text-zinc-400"}`}>
                      {sc.toFixed(0)}%
                    </span>
                    {(r.consecutive_hits ?? 0) >= 2 && (
                      <span className="text-[10px] text-violet-400 shrink-0 mx-1">{r.consecutive_hits}×</span>
                    )}
                    <div className="flex items-center gap-1.5 shrink-0 ml-auto" onClick={(e) => e.stopPropagation()}>
                      <Link href={`/charts?symbol=${encodeURIComponent(r.symbol)}&tf=1m`}
                        className="text-[10px] px-2 py-0.5 border border-zinc-800 text-zinc-500 hover:text-zinc-200 hover:border-zinc-600">
                        chart
                      </Link>
                      {isActive ? (
                        <span className="text-[10px] text-lime-500 uppercase font-medium">activo</span>
                      ) : (
                        <Link href={`/scalper?symbol=${encodeURIComponent(r.symbol)}`}
                          className="text-[10px] px-2 py-0.5 border border-lime-800 text-lime-400 hover:bg-lime-950/40">
                          operar
                        </Link>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </NavCard>

      </div>

      <div className="text-[10px] text-zinc-600">
        actualiza cada 15s
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Sub-components                                                      */
/* ------------------------------------------------------------------ */

function KpiCard({ label, value, sub, icon: Icon, tone = "neutral" }: {
  label: string; value: any; sub?: string; icon?: any; tone?: string;
}) {
  const color = {
    neutral: "text-zinc-100", accent: "text-lime-400", success: "text-emerald-400",
    warn: "text-amber-400", danger: "text-red-400",
  }[tone] || "text-zinc-100";

  return (
    <div className="border border-zinc-800 bg-zinc-950 p-3">
      <div className="flex items-start justify-between">
        <div className="text-[10px] uppercase tracking-[0.18em] text-zinc-500">{label}</div>
        {Icon && <Icon className="w-3.5 h-3.5 text-zinc-700" />}
      </div>
      <div className={`mt-1.5 text-xl font-light tabular-nums ${color}`}>{value}</div>
      {sub && <div className="text-[10px] text-zinc-500 mt-0.5">{sub}</div>}
    </div>
  );
}

function HitRateCard({ hr, error }: { hr: HitRate | null; error: boolean }) {
  const pct = (v: number | null | undefined, d = 0) => (v == null ? "—" : `${(Number(v) * 100).toFixed(d)}%`);
  const rate = hr?.hit_rate != null ? Number(hr.hit_rate) : null;
  // "Meta alcanzada" solo con n >= 200 y Wilson inferior >= 90 %
  const validated90 = hr != null && hr.n_resolved >= 200 && hr.wilson_lo != null && Number(hr.wilson_lo) >= HIT_RATE_TARGET;
  const color = rate == null ? "text-zinc-500" : validated90 ? "text-lime-400" : rate >= 0.5 ? "text-amber-400" : "text-red-400";
  const value = error ? "—" : !hr || hr.n_resolved === 0 ? "—" : pct(rate, 1);
  const sub = error ? "no se pudo cargar"
    : !hr || hr.n_resolved === 0 ? "sin evaluadas en 30 d"
    : `n=${hr.n_resolved} · IC95 ${pct(hr.wilson_lo)}–${pct(hr.wilson_hi)} · preliminar`;
  const tooltip = hr && !error
    ? `% de acierto del sistema, últimos 30 días (meta ${pct(HIT_RATE_TARGET)}).\n` +
      `Acierto = correctas / evaluadas (correctas + erróneas + parciales), solo predicciones direccionales; parcial = no acierto.\n` +
      `${hr.correct} correctas · ${hr.wrong} erróneas · ${hr.partial} parciales · entre decisivas ${pct(hr.hit_rate_decisive, 1)}.\n` +
      `Fuera: ${hr.no_data} sin datos para evaluar, ${hr.pending} pendientes, ${hr.neutral_excluded} neutrales.\n` +
      `IC 95 % de Wilson. Preliminar: sin EV, cobertura ni comparación con base.`
    : "% de acierto del sistema (v_hit_rate_kpi)";
  return (
    <div className="border border-zinc-800 bg-zinc-950 p-3 cursor-help" title={tooltip}>
      <div className="flex items-start justify-between">
        <div className="text-[10px] uppercase tracking-[0.18em] text-zinc-500">Acierto 30d</div>
        <Target className="w-3.5 h-3.5 text-zinc-700" />
      </div>
      <div className={`mt-1.5 text-xl font-light tabular-nums ${color}`}>{value}</div>
      <div className="text-[10px] text-zinc-500 mt-0.5">{sub}</div>
    </div>
  );
}

function NavCard({ href, title, icon: Icon, badge, badgeTone = "neutral", children }: {
  href: string; title: string; icon: any; badge?: string; badgeTone?: string; children: React.ReactNode;
}) {
  const badgeColor = {
    neutral: "text-zinc-400 border-zinc-700",
    success: "text-lime-400 border-lime-800",
    warn: "text-amber-400 border-amber-800",
    danger: "text-red-400 border-red-800",
    violet: "text-violet-300 border-violet-800",
  }[badgeTone] || "text-zinc-400 border-zinc-700";

  return (
    <Link href={href}
      className="border border-zinc-800 bg-zinc-950 px-3 py-2.5 hover:border-zinc-600 transition-colors group flex flex-col">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-1.5">
          <Icon className="w-3.5 h-3.5 text-zinc-600 group-hover:text-zinc-400 transition-colors" />
          <span className="text-[10px] uppercase tracking-[0.12em] text-zinc-400 group-hover:text-zinc-200 transition-colors font-medium">
            {title}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          {badge && (
            <span className={`text-[9px] uppercase tracking-wider border px-1.5 py-0.5 ${badgeColor}`}>
              {badge}
            </span>
          )}
          <ChevronRight className="w-3 h-3 text-zinc-700 group-hover:text-zinc-400 group-hover:translate-x-0.5 transition-all" />
        </div>
      </div>
      <div className="flex-1">{children}</div>
    </Link>
  );
}

function StateBadge({ state }: { state: string }) {
  const cls = {
    ENTERED: "bg-lime-950 text-lime-400 border-lime-900",
    CANDIDATE: "bg-emerald-950 text-emerald-400 border-emerald-900",
    WATCHLIST: "bg-amber-950 text-amber-400 border-amber-900",
    EXIT: "bg-red-950 text-red-400 border-red-900",
  }[state] || "bg-zinc-900 text-zinc-500 border-zinc-800";
  return <span className={`text-[9px] uppercase tracking-wider px-1.5 py-0.5 border ${cls}`}>{state}</span>;
}

function scoreColor(score: number): string {
  if (score >= 85) return "text-lime-400";
  if (score >= 75) return "text-emerald-400";
  if (score >= 60) return "text-amber-400";
  return "text-zinc-500";
}

function MiniKpi({ label, value, tone = "neutral", hint, href }: { label: string; value: any; tone?: string; hint?: string; href?: string }) {
  const color = {
    neutral: "text-zinc-200", success: "text-emerald-400", warn: "text-amber-400", danger: "text-red-400",
  }[tone] || "text-zinc-200";
  const Wrapper = href ? ({ children, className }: any) => (
    <Link href={href} className={`${className} cursor-pointer hover:border-zinc-700 transition-colors`}>{children}</Link>
  ) : ({ children, className }: any) => <div className={className}>{children}</div>;
  return (
    <Wrapper className="bg-zinc-900/50 px-2.5 py-2 border border-zinc-900 group relative">
      <div className="text-[9px] uppercase tracking-wider text-zinc-600 flex items-center gap-1">
        {label}
        {hint && <Info className="w-2.5 h-2.5 text-zinc-700 group-hover:text-zinc-400 cursor-help" />}
        {href && <ArrowRight className="w-2.5 h-2.5 text-zinc-700 group-hover:text-zinc-400" />}
      </div>
      <div className={`text-sm tabular-nums font-mono mt-0.5 ${color}`}>{value}</div>
      {hint && (
        <div className="absolute bottom-full left-0 mb-1 px-2 py-1 bg-zinc-800 border border-zinc-700 text-[10px] text-zinc-300 max-w-[220px] opacity-0 group-hover:opacity-100 transition-opacity pointer-events-none z-50 leading-tight">
          {hint}
        </div>
      )}
    </Wrapper>
  );
}

function humanizeExit(reason: string): string {
  const map: Record<string, string> = {
    stop: "Stop", target: "Target", score_broken: "Score roto", rotation: "Rotación",
    manual: "Manual", time_stop: "Time stop", trailing_stop: "Trailing",
    breakeven_stop: "Breakeven", session_end: "Fin sesión",
  };
  return map[reason] || reason;
}

function EffectivenessDiagnosis({ eff, exits }: { eff: Effectiveness; exits: ExitBreakdown[] }) {
  const issues: string[] = [];

  // Diagnósticos automáticos basados en las métricas
  if (eff.win_rate_pct < 35) {
    issues.push("Win rate muy bajo (<35%): las señales de entrada no están alineadas con el movimiento real del precio. Considerá subir el threshold de candidato o agregar filtros.");
  } else if (eff.win_rate_pct < 50 && (eff.reward_risk_ratio == null || eff.reward_risk_ratio < 2)) {
    issues.push("Win rate bajo con R:R insuficiente: necesitás que las ganadoras compensen más, o mejorar la selección de entrada.");
  }

  const stopTrades = exits.find((e) => e.exit_reason === "stop");
  const targetTrades = exits.find((e) => e.exit_reason === "target");
  if (stopTrades && targetTrades && stopTrades.trades > targetTrades.trades * 2) {
    issues.push(`Stops duplican targets (${stopTrades.trades} vs ${targetTrades.trades}): el stop puede estar demasiado apretado o la entrada se da en zonas de alta reversión.`);
  }

  if (eff.max_loss_streak >= 4) {
    issues.push(`Racha de ${eff.max_loss_streak} pérdidas seguidas: puede indicar que el sistema operó en un régimen desfavorable sin detenerse a tiempo.`);
  }

  if (eff.profit_factor != null && eff.profit_factor < 1) {
    issues.push(`Profit factor ${eff.profit_factor} (<1): las pérdidas superan las ganancias en volumen. El sistema no tiene ventaja estadística en este período.`);
  }

  if (eff.expected_value < 0) {
    issues.push(`Expected value negativo (${formatUsd(eff.expected_value)} / trade): en promedio cada trade pierde plata. Revisar señales o pausar hasta recalibrar.`);
  }

  if (issues.length === 0) return null;

  return (
    <div className="border border-amber-900/40 bg-amber-950/10 p-3">
      <div className="text-[10px] uppercase tracking-wider text-amber-400/80 mb-1.5">Diagnóstico</div>
      <div className="space-y-1.5">
        {issues.map((issue, i) => (
          <div key={i} className="text-[11px] text-amber-200/70 leading-snug flex gap-2">
            <span className="text-amber-400 mt-0.5 flex-shrink-0">▸</span>
            <span>{issue}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

"use client";
import { useEffect, useMemo, useState } from "react";
import { createClient } from "@/lib/supabase";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import SymbolLink from "@/components/SymbolLink";
import SubNav from "@/components/SubNav";
import { PORTFOLIO_TABS } from "@/lib/nav";
import { formatUsd, formatPct } from "@/lib/utils";

interface Position {
  id: string;
  symbol: string;
  side: string;
  size_units: number;
  entry_price: number;
  current_price: number | null;
  stop_price: number;
  target_price: number;
  unrealized_pnl_usd: number | null;
  unrealized_pnl_pct: number | null;
  allocation_pct: number | null;
  score_at_entry: number | null;
  current_score: number | null;
  opened_at: string;
  pool: string;
  strategy: string | null;
  max_hold_until: string | null;
}

interface DecisionLite {
  symbol: string;
  pool: string | null;
  justification: string | null;
  created_at: string;
  status: string;
}

interface CloseRequest {
  id: string;
  position_id: string;
  symbol: string;
  pool: string;
  status: "pending" | "processing" | "done" | "failed" | "not_found";
  requested_at: string;
  error: string | null;
  pnl_usd: number | null;
}

interface Trade {
  id: string;
  symbol: string;
  side: string;
  size_units: number;
  entry_price: number;
  exit_price: number;
  pnl_usd: number;
  pnl_pct: number;
  commission_usd: number | null;
  exit_reason: string | null;
  hold_hours: number | null;
  entry_at: string;
  exit_at: string;
  pool: string;
  strategy_name: string | null;
}

interface Equity {
  pool: string;
  ts: string;
  total_equity_usd: number;
  cash_usd: number;
  positions_value_usd: number;
  unrealized_pnl_usd: number | null;
  daily_pnl_pct: number | null;
  drawdown_from_hwm_pct: number | null;
  high_water_mark: number | null;
}

type PoolFilter = "all" | string;

export default function PortfolioPage() {
  const supabase = createClient();
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [positions, setPositions] = useState<Position[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [equity, setEquity] = useState<Equity[]>([]);
  const [selectedPool, setSelectedPool] = useState<PoolFilter>("all");
  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("pool");
    if (q) setSelectedPool(q);
  }, []);
  const [decisions, setDecisions] = useState<DecisionLite[]>([]);
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 30000); return () => clearInterval(t); }, []);

  useEffect(() => {
    supabase.auth.getSession().then(({ data: { session } }) => {
      if (!session) { router.push("/login"); return; }
      setLoading(false);
    });
  }, [router, supabase]);

  useEffect(() => {
    if (loading) return;
    async function load() {
      const [posRes, tradesRes, eqRes, decRes] = await Promise.all([
        supabase.from("positions").select("*"),
        supabase.from("trades").select("*").order("exit_at", { ascending: false }).limit(200),
        // Pedir muchos para capturar snapshots de todos los pools recientes
        supabase.from("equity_snapshots").select("*").order("ts", { ascending: false }).limit(500),
        supabase.from("decisions").select("symbol, pool, justification, created_at, status").eq("action", "BUY").in("status", ["executed", "approved"]).order("created_at", { ascending: false }).limit(300),
      ]);
      if (posRes.data) setPositions(posRes.data as Position[]);
      if (decRes.data) setDecisions(decRes.data as DecisionLite[]);
      if (tradesRes.data) setTrades(tradesRes.data as Trade[]);
      if (eqRes.data) setEquity(eqRes.data as Equity[]);
    }
    load();
    const iv = setInterval(() => { if (!document.hidden) load(); }, 15000);
    return () => clearInterval(iv);
  }, [supabase, loading]);

  // ── Cierre manual: el portal pide, el engine ejecuta (vende por el broker y registra el trade) ──
  const [closeReqs, setCloseReqs] = useState<CloseRequest[]>([]);
  useEffect(() => {
    if (loading) return;
    async function loadReqs() {
      const { data } = await supabase.from("position_close_requests").select("*")
        .gte("requested_at", new Date(Date.now() - 6 * 3600_000).toISOString()).order("requested_at", { ascending: false }).limit(50);
      if (data) setCloseReqs(data as CloseRequest[]);
    }
    loadReqs();
    const iv = setInterval(() => { if (!document.hidden) loadReqs(); }, 5000);
    return () => clearInterval(iv);
  }, [supabase, loading]);

  function requestFor(pos: Position): CloseRequest | undefined {
    return closeReqs.find((r) => r.position_id === pos.id && (r.status === "pending" || r.status === "processing"))
      ?? closeReqs.find((r) => r.position_id === pos.id && r.status === "failed");
  }

  async function handleClosePosition(pos: Position) {
    if (!confirm(`¿Cerrar ${pos.symbol} (${pos.pool}) a mercado?\n\nEl engine vende por el broker en los próximos 30 s. PnL actual: $${(pos.unrealized_pnl_usd ?? 0).toFixed(2)}`)) return;
    const { data: { user } } = await supabase.auth.getUser();
    const { error } = await supabase.from("position_close_requests").insert({
      position_id: pos.id, symbol: pos.symbol, pool: pos.pool, requested_by: user?.email ?? null,
    });
    if (error) { alert("No se pudo pedir el cierre: " + error.message); return; }
    setCloseReqs((prev) => [{ id: "tmp-" + pos.id, position_id: pos.id, symbol: pos.symbol, pool: pos.pool, status: "pending", requested_at: new Date().toISOString(), error: null, pnl_usd: null }, ...prev]);
  }

  /** Motivo de entrada: la decisión BUY ejecutada más reciente del mismo símbolo y pool, anterior o cercana a la apertura. */
  function reasonFor(p: Position): { tag: string; text: string } {
    const opened = new Date(p.opened_at).getTime();
    const d = decisions.find((x) => x.symbol === p.symbol && (x.pool ?? "core") === p.pool
      && new Date(x.created_at).getTime() <= opened + 5 * 60_000);
    const just = d?.justification ?? "";
    const m = just.match(/^\[([^\]]+)\]\s*(.*)$/s);
    const tag = p.strategy || (m ? m[1] : (just ? "scoring" : "—"));
    const text = m ? m[2] : just;
    return { tag, text: text.split(". ").slice(0, 2).join(". ") };
  }

  function holdLeft(p: Position): string | null {
    if (!p.max_hold_until) return null;
    const ms = new Date(p.max_hold_until).getTime() - now;
    if (ms <= 0) return "vence ahora";
    const h = Math.floor(ms / 3600_000), m = Math.floor((ms % 3600_000) / 60_000);
    return h >= 24 ? `${Math.floor(h / 24)}d ${h % 24}h` : `${h}h ${m}m`;
  }

  // Último snapshot POR POOL (no por pool y ts; una fila por pool)
  const latestByPool = useMemo(() => {
    const map = new Map<string, Equity>();
    for (const e of equity) {
      if (!map.has(e.pool)) map.set(e.pool, e); // primera aparición = más reciente (orden desc)
    }
    return Array.from(map.values()).sort((a, b) => a.pool.localeCompare(b.pool));
  }, [equity]);

  const pools = useMemo(() => latestByPool.map((e) => e.pool), [latestByPool]);

  // Agregado para el pool seleccionado (o todos)
  const aggregate = useMemo(() => {
    const pool_snapshots = selectedPool === "all" ? latestByPool : latestByPool.filter((e) => e.pool === selectedPool);
    const total_equity = pool_snapshots.reduce((s, e) => s + e.total_equity_usd, 0);
    const cash = pool_snapshots.reduce((s, e) => s + e.cash_usd, 0);
    const positions_value = pool_snapshots.reduce((s, e) => s + e.positions_value_usd, 0);
    const unrealized = pool_snapshots.reduce((s, e) => s + (e.unrealized_pnl_usd ?? 0), 0);
    // DD: cuando es "all" mostramos el peor; cuando es un pool específico el de ese pool
    const dd = selectedPool === "all"
      ? Math.max(0, ...pool_snapshots.map((e) => e.drawdown_from_hwm_pct ?? 0))
      : pool_snapshots[0]?.drawdown_from_hwm_pct ?? 0;
    return { total_equity, cash, positions_value, unrealized, dd };
  }, [latestByPool, selectedPool]);

  // Filtros por pool para posiciones y trades
  const filteredPositions = useMemo(() =>
    selectedPool === "all" ? positions : positions.filter((p) => p.pool === selectedPool)
  , [positions, selectedPool]);

  const filteredTrades = useMemo(() =>
    selectedPool === "all" ? trades : trades.filter((t) => t.pool === selectedPool)
  , [trades, selectedPool]);

  // Performance por pool (30d) desde los trades filtrados
  const perf = useMemo(() => {
    const since = Date.now() - 30 * 24 * 3600_000;
    const last30 = filteredTrades.filter((t) => new Date(t.exit_at).getTime() >= since);
    const n = last30.length;
    const wins = last30.filter((t) => t.pnl_usd > 0);
    const losses = last30.filter((t) => t.pnl_usd < 0);
    const totalPnl = last30.reduce((s, t) => s + t.pnl_usd, 0);
    const winRate = n > 0 ? wins.length / n : 0;
    const avgWin = wins.length > 0 ? wins.reduce((s, t) => s + t.pnl_usd, 0) / wins.length : 0;
    const avgLoss = losses.length > 0 ? losses.reduce((s, t) => s + t.pnl_usd, 0) / losses.length : 0;
    const pf = Math.abs(avgLoss * losses.length) > 0 ? (avgWin * wins.length) / Math.abs(avgLoss * losses.length) : 0;
    return { n, wins: wins.length, losses: losses.length, totalPnl, winRate, avgWin, avgLoss, pf };
  }, [filteredTrades]);

  if (loading) return null;

  return (
    <Shell current="portfolio">
      <SubNav tabs={PORTFOLIO_TABS} current="portfolio" />
      <div className="space-y-6">

        {/* Selector de pool */}
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-[10px] uppercase tracking-wider text-zinc-500 mr-2">Pool:</span>
          <PoolButton active={selectedPool === "all"} onClick={() => setSelectedPool("all")}>Todos</PoolButton>
          {pools.map((p) => (
            <PoolButton key={p} active={selectedPool === p} onClick={() => setSelectedPool(p)}>{p}</PoolButton>
          ))}
        </div>

        {/* Breakdown por pool — SIEMPRE visible */}
        <section>
          <h2 className="text-[11px] uppercase tracking-[0.2em] text-zinc-500 mb-2">// Equity por pool</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 lg:grid-cols-4 gap-3">
            {latestByPool.map((e) => (
              <PoolCard key={e.pool} snapshot={e}
                active={selectedPool === e.pool}
                onClick={() => setSelectedPool(selectedPool === e.pool ? "all" : e.pool)} />
            ))}
            {/* Card de total */}
            <div className={`border p-3 cursor-pointer transition-colors ${selectedPool === "all" ? "border-lime-500 bg-lime-950/20" : "border-zinc-700 bg-zinc-900/40 hover:border-zinc-500"}`}
              onClick={() => setSelectedPool("all")}>
              <div className="text-[10px] uppercase tracking-wider text-zinc-400">Σ TODOS</div>
              <div className="mt-1 text-xl font-light tabular-nums text-lime-400">{formatUsd(latestByPool.reduce((s, e) => s + e.total_equity_usd, 0))}</div>
              <div className="text-[10px] text-zinc-500 mt-1">{latestByPool.length} pools</div>
            </div>
          </div>
        </section>

        {/* Métricas globales (del pool seleccionado) */}
        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">
              // {selectedPool === "all" ? "Agregado de todos los pools" : `Pool: ${selectedPool}`}
            </h2>
          </div>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <Metric label="Equity" value={formatUsd(aggregate.total_equity)} tone="accent" />
            <Metric label="Cash disponible" value={formatUsd(aggregate.cash)} />
            <Metric label="En posiciones" value={formatUsd(aggregate.positions_value)}
              sub={`${aggregate.total_equity > 0 ? ((aggregate.positions_value / aggregate.total_equity) * 100).toFixed(1) : 0}% del equity`} />
            <Metric label="PnL no realizado" value={formatUsd(aggregate.unrealized)} tone={aggregate.unrealized >= 0 ? "success" : "danger"} />
          </div>
          <div className="mt-2 text-[10px] text-zinc-600">
            Drawdown desde HWM: <span className={(aggregate.dd ?? 0) > 0.08 ? "text-amber-400" : "text-zinc-400"}>{formatPct(aggregate.dd ?? 0)}</span>
          </div>
        </section>

        {/* Performance 30d */}
        <section>
          <h2 className="text-[11px] uppercase tracking-[0.2em] text-zinc-500 mb-2">// Performance (30 días{selectedPool !== "all" ? ` · ${selectedPool}` : ""})</h2>
          {perf.n > 0 ? (
            <div className="grid grid-cols-2 lg:grid-cols-6 gap-3">
              <Metric label="Trades" value={perf.n} />
              <Metric label="Win rate" value={formatPct(perf.winRate)} tone={perf.winRate >= 0.5 ? "success" : "warn"} />
              <Metric label="PnL total" value={formatUsd(perf.totalPnl)} tone={perf.totalPnl >= 0 ? "success" : "danger"} />
              <Metric label="Avg win" value={formatUsd(perf.avgWin)} tone="success" />
              <Metric label="Avg loss" value={formatUsd(perf.avgLoss)} tone="danger" />
              <Metric label="Profit factor" value={perf.pf.toFixed(2)} tone={perf.pf >= 1.5 ? "success" : perf.pf >= 1 ? "warn" : "danger"} />
            </div>
          ) : (
            <div className="border border-zinc-800 bg-zinc-950 p-4 text-xs text-zinc-600">Sin trades cerrados en los últimos 30 días para este pool.</div>
          )}
        </section>

        {/* Posiciones */}
        <section>
          <h2 className="text-[11px] uppercase tracking-[0.2em] text-zinc-500 mb-2">// Posiciones abiertas ({filteredPositions.length})</h2>
          {filteredPositions.length === 0 ? (
            <div className="border border-zinc-800 bg-zinc-950 p-4 text-xs text-zinc-600">No hay posiciones abiertas en este pool.</div>
          ) : (
            <>
              {/* MOBILE: cards */}
              <div className="md:hidden space-y-2">
                {filteredPositions.map((p) => {
                  const pnlPos = (p.unrealized_pnl_usd ?? 0) >= 0;
                  return (
                    <div key={p.id} className="border border-zinc-800 bg-zinc-950 p-3 text-xs">
                      <div className="flex items-start justify-between mb-2">
                        <div>
                          <div className="text-sm text-zinc-100 font-medium"><SymbolLink symbol={p.symbol} /></div>
                          <div className="text-[10px] uppercase text-zinc-500">{p.pool} · {p.side}</div>
                        </div>
                        <div className="text-right">
                          <div className={`text-base font-light tabular-nums ${pnlPos ? "text-emerald-400" : "text-red-400"}`}>
                            {formatUsd(p.unrealized_pnl_usd ?? 0)}
                          </div>
                          <div className={`text-[11px] tabular-nums ${pnlPos ? "text-emerald-400" : "text-red-400"}`}>
                            {((p.unrealized_pnl_pct ?? 0) * 100).toFixed(2)}%
                          </div>
                        </div>
                      </div>
                      {/* Distance to stop bar */}
                      {(() => {
                        const curr = p.current_price ?? p.entry_price;
                        const ds = curr > 0 ? ((curr - p.stop_price) / curr * 100) : 0;
                        const dsColor = ds < 1 ? "bg-red-500" : ds < 3 ? "bg-amber-500" : "bg-zinc-600";
                        const dsTextColor = ds < 1 ? "text-red-400" : ds < 3 ? "text-amber-400" : "text-zinc-500";
                        return (
                          <div className="mb-2">
                            <div className="flex items-center justify-between text-[10px] mb-0.5">
                              <span className={dsTextColor}>Dist. stop: {ds.toFixed(1)}%</span>
                              {ds < 1 && <span className="text-red-400 text-[9px]">⚠ Peligro</span>}
                            </div>
                            <div className="h-1 bg-zinc-800 rounded-full overflow-hidden">
                              <div className={`h-full rounded-full ${dsColor}`} style={{ width: `${Math.min(100, ds * 10)}%` }} />
                            </div>
                          </div>
                        );
                      })()}
                      {(() => { const r = reasonFor(p); const hl = holdLeft(p); return (
                        <div className="mb-2 text-[10px]">
                          <span className="uppercase tracking-wider px-1 py-0.5 border border-violet-900 text-violet-300 mr-1.5">{r.tag}</span>
                          {hl && <span className="text-amber-400">sale por tiempo en {hl}</span>}
                          {r.text && <div className="text-zinc-500 mt-1 leading-snug">{r.text}</div>}
                        </div>
                      ); })()}
                      <div className="grid grid-cols-4 gap-2 text-[11px]">
                        <KV k="Entry" v={`$${p.entry_price.toFixed(4)}`} />
                        <KV k="Current" v={`$${(p.current_price ?? p.entry_price).toFixed(4)}`} />
                        <KV k="Stop" v={`${(((p.stop_price - (p.current_price ?? p.entry_price)) / (p.current_price ?? p.entry_price)) * 100).toFixed(1)}%`} tone="danger" />
                        <KV k="Target" v={`+${(((p.target_price - (p.current_price ?? p.entry_price)) / (p.current_price ?? p.entry_price)) * 100).toFixed(1)}%`} tone="success" />
                      </div>
                      <div className="mt-2 pt-2 border-t border-zinc-900 flex items-center justify-between">
                        <span className="text-[10px] text-zinc-500">Abierta {new Date(p.opened_at).toLocaleString()}</span>
                        <CloseButton req={requestFor(p)} onClick={() => handleClosePosition(p)} />
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* DESKTOP: tabla */}
              <div className="hidden md:block">
            <Table headers={["Symbol", "Pool", "Por qué entró", "Entry", "Current", "PnL", "Stop", "Target", "Sale", ""]}>
              {filteredPositions.map((p) => {
                const pnlPos = (p.unrealized_pnl_usd ?? 0) >= 0;
                const curr = p.current_price ?? p.entry_price;
                const distStop = curr > 0 ? ((curr - p.stop_price) / curr * 100) : 0;
                const distTarget = curr > 0 ? ((p.target_price - curr) / curr * 100) : 0;
                const distStopColor = distStop < 1 ? "text-red-400 font-medium" : distStop < 3 ? "text-amber-400" : "text-zinc-400";
                const r = reasonFor(p);
                const hl = holdLeft(p);
                return (
                  <tr key={p.id} className="border-b border-zinc-900 align-top">
                    <td className="px-3 py-2">
                      <div className="text-zinc-100 font-medium"><SymbolLink symbol={p.symbol} /></div>
                      <div className="text-[9px] text-zinc-600 uppercase">{p.side}</div>
                    </td>
                    <td className="px-3 py-2 text-[10px] uppercase text-zinc-500">{p.pool}</td>
                    <td className="px-3 py-2 max-w-[320px]">
                      <span className="text-[9px] uppercase tracking-wider px-1 py-0.5 border border-violet-900 text-violet-300">{r.tag}</span>
                      {r.text && <div className="text-[10px] text-zinc-500 mt-1 leading-snug line-clamp-2" title={r.text}>{r.text}</div>}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">${p.entry_price.toFixed(4)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">${curr.toFixed(4)}</td>
                    <td className={`px-3 py-2 text-right tabular-nums ${pnlPos ? "text-emerald-400" : "text-red-400"}`}>
                      <div>{formatUsd(p.unrealized_pnl_usd ?? 0)}</div>
                      <div className="text-[10px]">{((p.unrealized_pnl_pct ?? 0) * 100).toFixed(2)}%</div>
                    </td>
                    <td className={`px-3 py-2 text-right tabular-nums ${distStopColor}`} title={`Stop: $${p.stop_price.toFixed(4)}`}>
                      <div>−{distStop.toFixed(1)}%{distStop < 1 && <span className="ml-1 text-[9px]">⚠</span>}</div>
                      <div className="text-[9px] text-zinc-600">${p.stop_price.toFixed(2)}</div>
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-emerald-400/80" title={`Target: $${p.target_price.toFixed(4)}`}>
                      <div>+{distTarget.toFixed(1)}%</div>
                      <div className="text-[9px] text-zinc-600">${p.target_price.toFixed(2)}</div>
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-[10px]">
                      {hl ? <span className="text-amber-400" title={`Salida por tiempo ${new Date(p.max_hold_until!).toLocaleString("es-AR")}`}>⏱ {hl}</span> : <span className="text-zinc-600">stop / target</span>}
                    </td>
                    <td className="px-3 py-2 text-right">
                      <CloseButton req={requestFor(p)} onClick={() => handleClosePosition(p)} />
                    </td>
                  </tr>
                );
              })}
            </Table>
              </div>
            </>
          )}
        </section>

        {/* Link to full history */}
        <section>
          <div className="border border-zinc-800 bg-zinc-950 p-3 flex items-center justify-between">
            <span className="text-[11px] text-zinc-500">{filteredTrades.length} trades cerrados</span>
            <a href={`/history${selectedPool !== "all" ? `?pool=${selectedPool}` : ""}`} className="text-[11px] text-lime-400 hover:underline uppercase tracking-wider">Ver historial completo →</a>
          </div>
        </section>

      </div>
    </Shell>
  );
}

function CloseButton({ req, onClick }: { req?: CloseRequest; onClick: () => void }) {
  if (req && (req.status === "pending" || req.status === "processing")) {
    const secs = Math.floor((Date.now() - new Date(req.requested_at).getTime()) / 1000);
    return (
      <span className="text-[10px] uppercase tracking-wider px-2 py-1 border border-amber-800 text-amber-400 animate-pulse whitespace-nowrap"
        title="El engine vende por el broker; si tarda más de 2 min, revisá que esté corriendo">
        cerrando… {secs}s
      </span>
    );
  }
  return (
    <div className="flex flex-col items-end gap-0.5">
      <button onClick={onClick}
        className="text-[10px] uppercase tracking-wider px-2 py-1 border border-zinc-800 text-zinc-500 hover:text-red-300 hover:border-red-800 transition-colors"
        title="Pedir cierre a mercado (lo ejecuta el engine por el broker)">
        Cerrar
      </button>
      {req?.status === "failed" && <span className="text-[9px] text-red-400 max-w-[180px] text-right leading-tight" title={req.error ?? ""}>falló: {req.error}</span>}
    </div>
  );
}

function PoolButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button onClick={onClick}
      className={`text-[11px] uppercase tracking-wider px-3 py-1.5 border transition-colors ${active ? "border-lime-500 text-lime-400 bg-lime-950/30" : "border-zinc-800 text-zinc-500 hover:text-zinc-200 hover:border-zinc-600"}`}>
      {children}
    </button>
  );
}

function PoolCard({ snapshot, active, onClick }: { snapshot: Equity; active: boolean; onClick: () => void }) {
  const unreal = snapshot.unrealized_pnl_usd ?? 0;
  const unrealColor = unreal > 0 ? "text-emerald-400" : unreal < 0 ? "text-red-400" : "text-zinc-500";
  return (
    <div onClick={onClick}
      className={`border p-3 cursor-pointer transition-colors ${active ? "border-lime-500 bg-lime-950/20" : "border-zinc-800 bg-zinc-950 hover:border-zinc-600"}`}>
      <div className="flex items-start justify-between">
        <div className="text-[10px] uppercase tracking-[0.18em] text-zinc-400">{snapshot.pool}</div>
        <div className="text-[9px] text-zinc-600">{new Date(snapshot.ts).toLocaleTimeString()}</div>
      </div>
      <div className="mt-1 text-xl font-light tabular-nums text-zinc-100">{formatUsd(snapshot.total_equity_usd)}</div>
      <div className="mt-1 flex items-center justify-between text-[10px]">
        <span className="text-zinc-500">cash {formatUsd(snapshot.cash_usd)}</span>
        <span className={unrealColor}>unr {formatUsd(unreal)}</span>
      </div>
    </div>
  );
}

function Metric({ label, value, tone = "neutral", sub }: { label: string; value: any; tone?: string; sub?: string }) {
  const color = { neutral: "text-zinc-100", accent: "text-lime-400", success: "text-emerald-400", warn: "text-amber-400", danger: "text-red-400" }[tone] || "text-zinc-100";
  return (
    <div className="border border-zinc-800 bg-zinc-950 p-4">
      <div className="text-[10px] uppercase tracking-[0.18em] text-zinc-500">{label}</div>
      <div className={`mt-2 text-xl font-light tabular-nums ${color}`}>{value}</div>
      {sub && <div className="text-[10px] text-zinc-600 mt-1">{sub}</div>}
    </div>
  );
}

function KV({ k, v, tone = "neutral" }: { k: string; v: string; tone?: string }) {
  const color = { neutral: "text-zinc-200", success: "text-emerald-400", warn: "text-amber-400", danger: "text-red-400" }[tone] || "text-zinc-200";
  return (
    <div>
      <div className="text-[9px] uppercase tracking-wider text-zinc-600">{k}</div>
      <div className={`tabular-nums ${color}`}>{v}</div>
    </div>
  );
}

function Table({ headers, children }: { headers: string[]; children: React.ReactNode }) {
  return (
    <div className="border border-zinc-800 bg-zinc-950 overflow-x-auto">
      <table className="w-full text-xs">
        <thead className="border-b border-zinc-800 text-[10px] uppercase tracking-wider text-zinc-500">
          <tr>{headers.map((h) => <th key={h} className={h.includes("$") || h.includes("%") || ["Size", "Entry", "Current", "Stop", "Target", "Score", "Hold (h)", "Trades"].includes(h) ? "text-right px-3 py-2" : "text-left px-3 py-2"}>{h}</th>)}</tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

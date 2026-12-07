"use client";
/**
 * Evidencia: qué está funcionando y qué no, con la muestra que lo respalda.
 *
 * Tres fuentes de evidencia, SIEMPRE separadas (nunca se suman):
 *   prospectivo = trades cerrados en paper (tabla trades / scalper_trades)
 *   shadow      = señales registradas sin operar (strategy_signals con metadata.shadow)
 *   backtest    = resultados retrospectivos (backtest_results o el campo result del registro)
 *
 * El estado epistémico, la hipótesis, el preregistro y el criterio de aceptación viven en
 * config.evidence.registry (lo edita el investigador). Los números vivos salen de la base.
 */
import { useEffect, useMemo, useState } from "react";
import { createClient } from "@/lib/supabase";
import { useRouter } from "next/navigation";
import Link from "next/link";
import Shell from "@/components/Shell";
import { formatUsd } from "@/lib/utils";
import { ChevronDown, ChevronRight } from "lucide-react";

interface RegistryEntry {
  id: string;
  label: string;
  verticals: string[];
  status: "validado" | "hipotesis" | "refutado" | "no_concluyente" | "baseline";
  mode: "paper" | "shadow" | "pausado" | "live";
  trade_tags: string[];
  hypothesis?: string;
  preregistered_at?: string;
  acceptance?: string;
  target_n?: number;
  result?: string;
  doc?: string;
  next?: string;
}

interface TradeRow { pool: string | null; strategy_name: string | null; pnl_usd: number; exit_at: string }
interface ScalperTradeRow { pnl_usd: number | null; status: string; closed_at: string | null }
interface SignalRow { strategy_name: string; pool: string | null; ts: string; metadata: any }
interface BacktestRow { strategy_name: string; total_trades: number; win_rate: number; profit_factor: number | null; total_return_pct: number; run_at: string; symbol: string; timeframe: string }

interface Stats { n: number; wins: number; wr: number | null; lo: number | null; hi: number | null; ev: number | null; pf: number | null; pnl: number }

/** Intervalo de Wilson al 95% para una proporción. */
function wilson(wins: number, n: number): [number, number] {
  if (n === 0) return [0, 0];
  const z = 1.96, p = wins / n, d = 1 + z * z / n;
  const c = (p + z * z / (2 * n)) / d;
  const h = (z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / d;
  return [Math.max(0, c - h), Math.min(1, c + h)];
}

function stats(pnls: number[]): Stats {
  const n = pnls.length;
  if (n === 0) return { n: 0, wins: 0, wr: null, lo: null, hi: null, ev: null, pf: null, pnl: 0 };
  const wins = pnls.filter((x) => x > 0).length;
  const gw = pnls.filter((x) => x > 0).reduce((a, b) => a + b, 0);
  const gl = Math.abs(pnls.filter((x) => x <= 0).reduce((a, b) => a + b, 0));
  const [lo, hi] = wilson(wins, n);
  return { n, wins, wr: wins / n, lo, hi, ev: pnls.reduce((a, b) => a + b, 0) / n, pf: gl > 0 ? gw / gl : (gw > 0 ? Infinity : null), pnl: pnls.reduce((a, b) => a + b, 0) };
}

const STATUS_META: Record<RegistryEntry["status"], { label: string; cls: string }> = {
  validado: { label: "Validado", cls: "border-emerald-700 text-emerald-400 bg-emerald-950/30" },
  baseline: { label: "Baseline / Champion", cls: "border-lime-800 text-lime-400 bg-lime-950/20" },
  hipotesis: { label: "Hipótesis", cls: "border-amber-800 text-amber-400 bg-amber-950/20" },
  no_concluyente: { label: "No concluyente", cls: "border-zinc-700 text-zinc-400" },
  refutado: { label: "Refutado", cls: "border-red-800 text-red-400 bg-red-950/20" },
};
const MODE_META: Record<RegistryEntry["mode"], { label: string; cls: string }> = {
  paper: { label: "opera en paper", cls: "text-zinc-300" },
  shadow: { label: "shadow (no opera)", cls: "text-violet-300" },
  pausado: { label: "pausado", cls: "text-amber-400" },
  live: { label: "LIVE", cls: "text-red-400" },
};

export default function EvidencePage() {
  const supabase = createClient();
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [registry, setRegistry] = useState<RegistryEntry[]>([]);
  const [trades, setTrades] = useState<TradeRow[]>([]);
  const [scalperTrades, setScalperTrades] = useState<ScalperTradeRow[]>([]);
  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [backtests, setBacktests] = useState<BacktestRow[]>([]);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [window, setWindow] = useState<"30d" | "all">("all");

  useEffect(() => {
    supabase.auth.getSession().then(({ data: { session } }) => {
      if (!session) { router.push("/login"); return; }
      setLoading(false);
    });
  }, [router, supabase]);

  useEffect(() => {
    if (loading) return;
    async function load() {
      const [regRes, trRes, stRes, sigRes, btRes] = await Promise.all([
        supabase.from("config").select("value").eq("key", "evidence.registry").maybeSingle(),
        supabase.from("trades").select("pool, strategy_name, pnl_usd, exit_at").order("exit_at", { ascending: false }).limit(2000),
        supabase.from("scalper_trades").select("pnl_usd, status, closed_at").eq("status", "closed").limit(2000),
        supabase.from("strategy_signals").select("strategy_name, pool, ts, metadata").eq("action", "BUY").contains("metadata", { shadow: true }).order("ts", { ascending: false }).limit(1000),
        supabase.from("backtest_results").select("strategy_name, total_trades, win_rate, profit_factor, total_return_pct, run_at, symbol, timeframe").order("run_at", { ascending: false }).limit(100),
      ]);
      if (Array.isArray(regRes.data?.value)) setRegistry(regRes.data!.value as RegistryEntry[]);
      if (trRes.data) setTrades(trRes.data as TradeRow[]);
      if (stRes.data) setScalperTrades(stRes.data as ScalperTradeRow[]);
      if (sigRes.data) setSignals(sigRes.data as SignalRow[]);
      if (btRes.data) setBacktests(btRes.data as BacktestRow[]);
    }
    load();
    const iv = setInterval(() => { if (!document.hidden) load(); }, 30000);
    return () => clearInterval(iv);
  }, [supabase, loading]);

  const since = window === "30d" ? Date.now() - 30 * 24 * 3600_000 : 0;

  const rows = useMemo(() => registry.map((e) => {
    const byVertical: Record<string, Stats> = {};
    for (const v of e.verticals) {
      let pnls: number[];
      if (e.id === "scalper") {
        pnls = scalperTrades.filter((t) => t.closed_at && new Date(t.closed_at).getTime() >= since).map((t) => Number(t.pnl_usd ?? 0));
      } else {
        pnls = trades.filter((t) => t.pool === v && e.trade_tags.includes(t.strategy_name ?? "") && new Date(t.exit_at).getTime() >= since).map((t) => Number(t.pnl_usd));
      }
      byVertical[v] = stats(pnls);
    }
    const shadowN = signals.filter((s) => e.trade_tags.includes(s.strategy_name) && new Date(s.ts).getTime() >= since).length;
    const bt = backtests.filter((b) => e.trade_tags.includes(b.strategy_name));
    const totalN = Object.values(byVertical).reduce((a, s) => a + s.n, 0);
    return { e, byVertical, shadowN, bt, totalN };
  }), [registry, trades, scalperTrades, signals, backtests, since]);

  if (loading) return null;

  return (
    <Shell current="evidence">
      <div className="space-y-4">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <p className="text-[11px] text-zinc-500 max-w-3xl leading-relaxed">
            Una fila por estrategia. <span className="text-zinc-300">Prospectivo</span> son operaciones cerradas en paper;
            <span className="text-violet-300"> shadow</span> son señales registradas sin operar;
            <span className="text-zinc-300"> backtest</span> es retrospectivo. No se suman entre sí.
            El win rate lleva su intervalo de confianza (Wilson 95%): con n chico el intervalo es tan ancho que no dice nada, y eso es información.
          </p>
          <div className="flex gap-1">
            {(["30d", "all"] as const).map((w) => (
              <button key={w} onClick={() => setWindow(w)}
                className={`text-[10px] uppercase tracking-wider px-2 py-1 border ${window === w ? "border-lime-500 text-lime-400 bg-lime-950/30" : "border-zinc-800 text-zinc-500 hover:text-zinc-300"}`}>
                {w === "30d" ? "30 días" : "todo"}
              </button>
            ))}
          </div>
        </div>

        {registry.length === 0 ? (
          <div className="border border-zinc-800 bg-zinc-950 p-4 text-xs text-zinc-600">Sin registro de estrategias (config <code>evidence.registry</code>).</div>
        ) : (
          <div className="border border-zinc-800 bg-zinc-950 overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="border-b border-zinc-800 text-[10px] uppercase tracking-wider text-zinc-500">
                <tr>
                  <th className="text-left px-3 py-2 w-6"></th>
                  <th className="text-left px-3 py-2">Estrategia</th>
                  <th className="text-left px-3 py-2">Estado</th>
                  <th className="text-left px-3 py-2">Vertical</th>
                  <th className="text-right px-3 py-2" title="Operaciones cerradas en paper">n prosp.</th>
                  <th className="text-right px-3 py-2">Win rate (IC95)</th>
                  <th className="text-right px-3 py-2">EV/op</th>
                  <th className="text-right px-3 py-2">PF</th>
                  <th className="text-right px-3 py-2">PnL</th>
                  <th className="text-right px-3 py-2" title="Señales shadow registradas">shadow</th>
                  <th className="text-left px-3 py-2">Progreso al criterio</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ e, byVertical, shadowN, bt, totalN }) => {
                  const isOpen = !!open[e.id];
                  const verts = e.verticals;
                  const target = e.target_n ?? 30;
                  const progressN = e.mode === "shadow" ? shadowN : totalN;
                  const pct = Math.min(100, Math.round((progressN / target) * 100));
                  return (
                    <>
                      {verts.map((v, i) => {
                        const s = byVertical[v];
                        const first = i === 0;
                        return (
                          <tr key={`${e.id}-${v}`} className={`border-b border-zinc-900/70 ${first ? "border-t border-zinc-800" : ""} hover:bg-zinc-900/30`}>
                            <td className="px-3 py-2 align-top">
                              {first && (
                                <button onClick={() => setOpen((o) => ({ ...o, [e.id]: !o[e.id] }))} className="text-zinc-500 hover:text-zinc-200">
                                  {isOpen ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
                                </button>
                              )}
                            </td>
                            <td className="px-3 py-2 align-top">
                              {first && (
                                <>
                                  <div className="text-zinc-100 font-medium">{e.label}</div>
                                  <div className={`text-[10px] ${MODE_META[e.mode].cls}`}>{MODE_META[e.mode].label}</div>
                                </>
                              )}
                            </td>
                            <td className="px-3 py-2 align-top">
                              {first && <span className={`text-[9px] uppercase tracking-wider px-1.5 py-0.5 border ${STATUS_META[e.status].cls}`}>{STATUS_META[e.status].label}</span>}
                            </td>
                            <td className="px-3 py-2 text-[10px] uppercase text-zinc-400">{v}</td>
                            <td className="px-3 py-2 text-right tabular-nums text-zinc-200">{s.n}</td>
                            <td className="px-3 py-2 text-right tabular-nums">
                              {s.wr == null ? <span className="text-zinc-600">—</span> : (
                                <span className={s.wr >= 0.5 ? "text-emerald-400" : s.wr >= 0.35 ? "text-amber-400" : "text-red-400"}>
                                  {(s.wr * 100).toFixed(0)}%
                                  <span className="text-zinc-600 text-[10px]"> [{(s.lo! * 100).toFixed(0)}–{(s.hi! * 100).toFixed(0)}]</span>
                                </span>
                              )}
                            </td>
                            <td className={`px-3 py-2 text-right tabular-nums ${s.ev == null ? "text-zinc-600" : s.ev >= 0 ? "text-emerald-400" : "text-red-400"}`}>{s.ev == null ? "—" : formatUsd(s.ev)}</td>
                            <td className={`px-3 py-2 text-right tabular-nums ${s.pf == null ? "text-zinc-600" : s.pf >= 1 ? "text-emerald-400" : "text-red-400"}`}>{s.pf == null ? "—" : s.pf === Infinity ? "∞" : s.pf.toFixed(2)}</td>
                            <td className={`px-3 py-2 text-right tabular-nums ${s.n === 0 ? "text-zinc-600" : s.pnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>{s.n === 0 ? "—" : formatUsd(s.pnl)}</td>
                            <td className="px-3 py-2 text-right tabular-nums text-violet-300">{first ? (shadowN || <span className="text-zinc-600">—</span>) : ""}</td>
                            <td className="px-3 py-2 align-top min-w-[180px]">
                              {first && (
                                <div>
                                  <div className="flex items-center gap-2">
                                    <div className="h-1 flex-1 bg-zinc-800 overflow-hidden"><div className={`h-full ${pct >= 100 ? "bg-emerald-500" : "bg-zinc-500"}`} style={{ width: `${pct}%` }} /></div>
                                    <span className="text-[10px] tabular-nums text-zinc-400">{progressN}/{target}</span>
                                  </div>
                                  <div className="text-[9px] text-zinc-600 mt-0.5">{e.mode === "shadow" ? "señales shadow" : "operaciones"} requeridas para evaluar</div>
                                </div>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                      {isOpen && (
                        <tr key={`${e.id}-detail`} className="border-b border-zinc-800 bg-zinc-900/30">
                          <td></td>
                          <td colSpan={10} className="px-3 py-3">
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-2 text-[11px]">
                              <Field k="Hipótesis" v={e.hypothesis} />
                              <Field k="Criterio de aceptación (preregistrado)" v={e.acceptance} extra={e.preregistered_at ? `fijado el ${e.preregistered_at}` : "sin fecha de preregistro"} />
                              {e.result && <Field k="Resultado retrospectivo / postmortem" v={e.result} tone="warn" />}
                              <Field k="Próximo paso" v={e.next} />
                              {bt.length > 0 && (
                                <div className="md:col-span-2">
                                  <div className="text-[9px] uppercase tracking-wider text-zinc-600 mb-1">Backtests guardados (retrospectivo)</div>
                                  <div className="flex flex-wrap gap-2">
                                    {bt.slice(0, 6).map((b, i) => (
                                      <span key={i} className="border border-zinc-800 px-2 py-1 text-[10px] text-zinc-400">
                                        {b.symbol} {b.timeframe} · n={b.total_trades} · WR {(b.win_rate * 100).toFixed(0)}% · PF {b.profit_factor?.toFixed(2) ?? "—"} · {(b.total_return_pct * 100).toFixed(1)}%
                                      </span>
                                    ))}
                                  </div>
                                </div>
                              )}
                              {e.doc && <div className="text-[10px] text-zinc-600">Documento: <code className="text-zinc-400">{e.doc}</code> (proyecto)</div>}
                            </div>
                          </td>
                        </tr>
                      )}
                    </>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="text-[10px] text-zinc-600 leading-relaxed max-w-3xl">
          Reglas de lectura: una estrategia pasa a <span className="text-emerald-400">validado</span> solo cuando cumple su criterio preregistrado con evidencia prospectiva.
          Un backtest positivo la deja en <span className="text-amber-400">hipótesis</span>. Cambiar el criterio después de ver los datos no está permitido; si hace falta, se registra como experimento nuevo.
          El registro se edita en <Link href="/config" className="text-lime-400 hover:underline">Sistema → Configuración</Link> (<code>evidence.registry</code>).
        </div>
      </div>
    </Shell>
  );
}

function Field({ k, v, extra, tone }: { k: string; v?: string; extra?: string; tone?: "warn" }) {
  return (
    <div>
      <div className="text-[9px] uppercase tracking-wider text-zinc-600 mb-0.5">{k}</div>
      <div className={`leading-snug ${tone === "warn" ? "text-amber-200/80" : "text-zinc-300"}`}>{v || <span className="text-zinc-600">—</span>}</div>
      {extra && <div className="text-[9px] text-zinc-600 mt-0.5">{extra}</div>}
    </div>
  );
}

"use client";
/**
 * Panel de "Analizar": veredicto + contexto + lo que se ve ahora con su medición.
 * No muestra "confianza %" ni scores: solo números medidos (E23) y hechos del gráfico.
 */
import Link from "next/link";
import { Save } from "lucide-react";
import { tfName, type AnalysisResult, type Finding, type Scenario } from "@/lib/analyzer";
import { trendlineMeasuredText } from "@/lib/evidenceE24";
import { E23_META, LEADS, SCOPE_NOTE, STATUS_COLOR, STATUS_LABEL, formatStats, formatLive, liveKey, type EvidenceStatus, type LiveIndex } from "@/lib/evidence";

const fmtPrice = (v: number) => v.toLocaleString("en", { maximumSignificantDigits: 6 });
const pctFrom = (v: number, ref: number) => `${v >= ref ? "+" : "−"}${Math.abs((v / ref - 1) * 100).toFixed(1)} %`;

export function StatusBadge({ status }: { status: EvidenceStatus }) {
  return (
    <span className="inline-flex items-center gap-1 text-[9px] uppercase tracking-wider px-1.5 py-0.5 border whitespace-nowrap flex-shrink-0"
      style={{ color: STATUS_COLOR[status], borderColor: `${STATUS_COLOR[status]}55` }}>
      <span className="w-1.5 h-1.5 rounded-full" style={{ background: STATUS_COLOR[status] }} />
      {STATUS_LABEL[status]}
    </span>
  );
}

export function FindingRow({ f, selected, onSelect, live }: { f: Finding; selected?: boolean; onSelect?: () => void; live?: LiveIndex }) {
  const lv = live?.[liveKey(f.name, f.bias)];
  return (
    <div onClick={onSelect}
      className={`border px-2 py-1.5 ${onSelect ? "cursor-pointer hover:border-zinc-600" : ""} ${selected ? "border-zinc-400" : "border-zinc-800"}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] text-zinc-200">
          {f.bias === "bullish" ? "▲" : "▼"} {f.name}
          <span className="text-zinc-600"> · {f.state}</span>
        </span>
        <StatusBadge status={f.status} />
      </div>
      <div className="text-[10px] text-zinc-500 mt-1 leading-snug tabular-nums">
        {f.stats ? `${f.state === "en formación" ? "Cuando se confirma: " : ""}${formatStats(f.stats)}` : "Sin casos medidos: no hay evidencia de que anticipe algo."}
      </div>
      {lv && <div className="text-[10px] text-zinc-600 mt-0.5 leading-snug tabular-nums">{formatLive(lv)}</div>}
    </div>
  );
}

const SCN_COLOR: Record<Scenario["key"], string> = { base: "#a1a1aa", alcista: "#34d399", bajista: "#f87171" };

function ScenarioRow({ s, price, leaning }: { s: Scenario; price: number; leaning: boolean }) {
  return (
    <div className="border px-2 py-1.5" style={{ borderColor: leaning ? `${SCN_COLOR[s.key]}99` : "#27272a" }}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-medium" style={{ color: SCN_COLOR[s.key] }}>{s.title}</span>
        {leaning && <span className="text-[9px] uppercase tracking-wider text-zinc-400">hacia acá se inclina</span>}
      </div>
      <div className="text-[10px] text-zinc-400 mt-1 leading-snug">{s.trigger}</div>
      {s.target != null && (
        <div className="text-[10px] text-zinc-300 mt-0.5 leading-snug tabular-nums">
          Objetivo ${fmtPrice(s.target)} <span className="text-zinc-500">({pctFrom(s.target, price)})</span>
          <span className="text-zinc-500"> · {s.targetSource}</span>
        </div>
      )}
      {s.target == null && <div className="text-[10px] text-zinc-300 mt-0.5 leading-snug tabular-nums">{s.targetSource}</div>}
      <div className="text-[10px] text-zinc-600 mt-0.5 leading-snug">{s.measuredText}</div>
    </div>
  );
}

interface Props {
  live?: LiveIndex;
  analysis: AnalysisResult;
  selectedId?: string | null;
  onSelectFinding?: (f: Finding) => void;
  onSave?: () => void;
  onClose: () => void;
}

export default function AnalysisPanel({ analysis, selectedId, onSelectFinding, onSave, onClose, live }: Props) {
  const a = analysis;
  const c = a.context;
  const tone = a.verdict === "SEÑAL" ? (a.side === "long" ? "text-emerald-400" : "text-red-400")
    : a.verdict === "OBSERVAR" ? "text-amber-400" : "text-zinc-300";
  const trendTone = c.trend === "alcista" ? "text-emerald-400" : c.trend === "bajista" ? "text-red-400" : "text-zinc-400";

  return (
    <div className="text-zinc-300">
      {/* 1. Veredicto */}
      <div className="px-3 py-2.5 border-b border-zinc-800 bg-zinc-900/40 sticky top-0 z-10 backdrop-blur">
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className={`text-base font-semibold tracking-tight ${tone}`}>{a.headline}</div>
            <div className="text-[10px] text-zinc-500 mt-0.5">{a.symbol} · {a.timeframe} · {new Date(a.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>
          </div>
          <div className="flex items-center gap-1.5">
            {onSave && (
              <button onClick={onSave} className="p-1 text-zinc-600 hover:text-zinc-200" title="Guardar este análisis">
                <Save className="w-3.5 h-3.5" />
              </button>
            )}
            <button onClick={onClose} className="text-zinc-600 hover:text-zinc-300 text-lg leading-none" title="Cerrar">×</button>
          </div>
        </div>
        <div className="text-[11px] text-zinc-400 mt-1.5 leading-snug">{a.explanation}</div>
      </div>

      {/* 2. Proyección: escenarios */}
      {a.outlook.scenarios.length > 0 && (
        <div className="px-3 py-2 border-b border-zinc-800 space-y-1.5">
          <div className="text-[9px] uppercase tracking-wider text-zinc-600">Escenarios · próximas {c.range?.horizon ?? 20} velas</div>
          {a.outlook.scenarios.map((sc) => (
            <ScenarioRow key={sc.key} s={sc} price={a.price} leaning={sc.key === a.outlook.lean} />
          ))}
        </div>
      )}

      {/* 3. Por qué: lo que empuja hacia cada lado */}
      <div className="px-3 py-2 border-b border-zinc-800">
        <div className="text-[9px] uppercase tracking-wider text-zinc-600 mb-1.5">
          Por qué · {a.outlook.reasons.filter((r) => r.dir > 0).length} a favor de subir, {a.outlook.reasons.filter((r) => r.dir < 0).length} de bajar
        </div>
        <ul className="space-y-0.5 text-[11px] leading-snug">
          {a.outlook.reasons.map((r, i) => (
            <li key={i} className="flex gap-1.5">
              <span className={r.dir > 0 ? "text-emerald-400" : r.dir < 0 ? "text-red-400" : "text-zinc-600"}>{r.dir > 0 ? "▲" : r.dir < 0 ? "▼" : "•"}</span>
              <span className="text-zinc-300">{r.text}{r.measured && <span className="text-zinc-600"> · {r.measured}</span>}</span>
            </li>
          ))}
        </ul>
        {a.outlook.higher.length === 0 && (
          <div className="text-[10px] text-zinc-600 mt-1">Sin datos de temporalidades mayores ({tfName("1d")}, {tfName("1w")}) para este activo.</div>
        )}
        <div className="text-[10px] text-zinc-600 mt-1.5 leading-snug">
          En el gráfico: letras = giros del precio (HH y HL: máximos y mínimos más altos; LH y LL: más bajos) · línea verde = soporte dinámico, roja = resistencia dinámica, círculos = toques · cajas = zonas de soporte, resistencia y objetivo · línea blanca = camino proyectado · líneas punteadas grises = rango esperado. {trendlineMeasuredText()}
        </div>
      </div>

      {/* 4. Contexto: hechos, no señales */}
      <div className="px-3 py-2 border-b border-zinc-800">
        <div className="text-[9px] uppercase tracking-wider text-zinc-600 mb-1.5">Contexto · describe, no predice</div>
        <dl className="grid grid-cols-[84px_1fr] gap-x-2 gap-y-1 text-[11px] tabular-nums">
          <dt className="text-zinc-500">Tendencia</dt>
          <dd className={trendTone} title={c.trendText}>{c.trend}</dd>
          <dt className="text-zinc-500">Resistencia</dt>
          <dd>{c.resistance ? <>${fmtPrice(c.resistance.price)} <span className="text-zinc-600">{pctFrom(c.resistance.price, a.price)}</span></> : <span className="text-zinc-600">sin nivel cercano</span>}</dd>
          <dt className="text-zinc-500">Soporte</dt>
          <dd>{c.support ? <>${fmtPrice(c.support.price)} <span className="text-zinc-600">{pctFrom(c.support.price, a.price)}</span></> : <span className="text-zinc-600">sin nivel cercano</span>}</dd>
          <dt className="text-zinc-500">Volatilidad</dt>
          <dd>{c.atrPct.toFixed(2)} % por vela <span className="text-zinc-600">· RSI {c.rsi.toFixed(0)} · vol {c.volumeRatio.toFixed(1)}×</span></dd>
          {c.range && (
            <>
              <dt className="text-zinc-500">Rango {c.range.horizon} velas</dt>
              <dd>
                ${fmtPrice(c.range.lower)} – ${fmtPrice(c.range.upper)}
                <div className="text-[10px] text-zinc-600 leading-snug">
                  {c.range.measuredCoveragePct != null
                    ? `Medido${a.inScope ? "" : " en cripto 1h y 4h"}: el precio terminó dentro de una banda así el ${c.range.measuredCoveragePct.toFixed(0)} % de las veces.`
                    : "Banda por volatilidad reciente (sin medir)."}
                </div>
              </dd>
            </>
          )}
        </dl>
      </div>

      {/* 3. Lo que se ve ahora, con su medición */}
      <div className="px-3 py-2 border-b border-zinc-800 space-y-1.5">
        <div className="text-[9px] uppercase tracking-wider text-zinc-600">Patrones activos · con su medición</div>
        {!a.inScope && a.findings.length > 0 && <div className="text-[10px] text-amber-200/70 leading-snug">{SCOPE_NOTE}</div>}
        {a.findings.length === 0 ? (
          <div className="text-[11px] text-zinc-600">Ninguno formándose ni recién roto. El botón Patrones muestra también los pasados.</div>
        ) : a.findings.map((f) => (
          <FindingRow key={f.id} f={f} live={live} selected={selectedId === f.id}
            onSelect={f.pattern && onSelectFinding ? () => onSelectFinding(f) : undefined} />
        ))}
      </div>

      {/* 4. Pistas en medición */}
      <div className="px-3 py-2 border-b border-zinc-800 space-y-1.5">
        <div className="text-[9px] uppercase tracking-wider text-zinc-600">Pistas en medición · todavía no se operan</div>
        {LEADS.map((l) => (
          <Link key={l.id} href={l.href} className="block border border-zinc-800 px-2 py-1.5 hover:border-zinc-600">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] text-zinc-300">{l.title}</span>
              <StatusBadge status={l.status} />
            </div>
            <div className="text-[10px] text-zinc-500 mt-1 leading-snug">{l.detail}</div>
          </Link>
        ))}
      </div>

      {/* 5. Cómo se midió */}
      <div className="px-3 py-2 text-[10px] text-zinc-600 leading-snug">
        Medición {E23_META.experiment}: {E23_META.symbols} monedas, velas de {E23_META.timeframes}, {E23_META.period}, costo {E23_META.costPct.toString().replace(".", ",")} % ida y vuelta,
        entrada a la apertura de la vela siguiente. De {E23_META.nTests} tipos de señal con muestra suficiente, {E23_META.passed.length === 0 ? "ninguno" : E23_META.passed.length} le
        ganó a los costos con corrección por pruebas múltiples. <Link href="/evidence" className="underline hover:text-zinc-300">Ver evidencia</Link>
      </div>
    </div>
  );
}

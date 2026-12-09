"use client";
/**
 * Tarjetas del botón "Patrones": todos los patrones detectados en el gráfico visible, agrupados por fase.
 * Ninguno se esconde por no tener ventaja medida: la medición va escrita en cada tarjeta.
 */
import type { ChartPattern, PatternOutcome, PatternPhase } from "@/lib/chartPatterns";
import { SCOPE_NOTE, formatStats, formatLive, liveKey, type EvidenceStatus, type UnitStats, type LiveIndex } from "@/lib/evidence";
import { StatusBadge } from "@/components/AnalysisPanel";

export interface DrawnPattern {
  id: string;
  p: ChartPattern;
  status: EvidenceStatus;
  stats: UnitStats | null;
  phase: PatternPhase;
  outcome: PatternOutcome | null;
}

const fmt = (v: number) => v.toLocaleString("en", { maximumSignificantDigits: 6 });

const PHASES: { phase: PatternPhase; title: string; hint: string; color: string }[] = [
  { phase: "formando", title: "Formándose", hint: "Todavía no rompieron: muestran hacia dónde puede salir el precio.", color: "#fbbf24" },
  { phase: "vigente", title: "Rompieron hace poco", hint: "La ruptura ya ocurrió y el movimiento puede seguir en curso.", color: "#e4e4e7" },
  { phase: "pasado", title: "Pasados", hint: "Historia del gráfico: cómo se comportó el precio antes.", color: "#71717a" },
];

const OUTCOME_TEXT: Record<PatternOutcome, { text: string; cls: string }> = {
  objetivo: { text: "llegó al objetivo", cls: "text-emerald-400" },
  stop: { text: "tocó el stop", cls: "text-red-400" },
  abierto: { text: "sigue en curso", cls: "text-zinc-400" },
};

interface Props {
  patterns: DrawnPattern[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onHover?: (id: string | null) => void;
  onClear: () => void;
  live?: LiveIndex;
  inScope?: boolean;
}

export default function PatternCards({ patterns, selectedId, onSelect, onHover, onClear, live, inScope = true }: Props) {
  const resolved = patterns.filter((d) => d.outcome === "objetivo" || d.outcome === "stop");
  const reached = resolved.filter((d) => d.outcome === "objetivo").length;
  return (
    <div className="border border-zinc-800 bg-zinc-950 p-3">
      <div className="flex items-center justify-between mb-2 gap-3">
        <span className="text-[10px] uppercase tracking-wider text-zinc-400">
          Patrones en el gráfico visible · {patterns.length}
          {resolved.length > 0 && (
            <span className="text-zinc-600 normal-case tracking-normal"> · en este gráfico, {reached} de {resolved.length} ya resueltos llegaron al objetivo</span>
          )}
        </span>
        <button onClick={onClear} className="text-[9px] uppercase tracking-wider text-zinc-600 hover:text-zinc-300">limpiar</button>
      </div>
      {!inScope && patterns.length > 0 && <div className="text-[10px] text-amber-200/70 leading-snug mb-2">{SCOPE_NOTE}</div>}
      {patterns.length === 0 ? (
        <div className="text-[11px] text-zinc-600 py-1">
          El detector no encontró ninguna figura en las velas visibles. Alejá el gráfico para incluir más velas y volvé a pulsar Patrones.
        </div>
      ) : PHASES.map(({ phase, title, hint, color }) => {
        const group = patterns.filter((d) => d.phase === phase);
        if (group.length === 0) return null;
        return (
          <div key={phase} className="mb-3 last:mb-0">
            <div className="flex items-baseline gap-2 mb-1.5">
              <span className="text-[10px] uppercase tracking-wider" style={{ color }}>{title} · {group.length}</span>
              <span className="text-[10px] text-zinc-600">{hint}</span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
              {group.map(({ id, p, status, stats, outcome }) => {
                const isSelected = selectedId === id;
                const isOther = selectedId != null && !isSelected;
                const lv = live?.[liveKey(p.name, p.bias)];
                return (
                  <div key={id} onClick={() => onSelect(isSelected ? null : id)}
                    onMouseEnter={() => onHover?.(id)} onMouseLeave={() => onHover?.(null)}
                    title="Pasá el cursor para resaltarlo en el gráfico; click para dejarlo fijo con entrada, stop y objetivo"
                    className={`border px-3 py-2 cursor-pointer transition-opacity hover:border-zinc-500 ${isOther ? "opacity-40" : ""}`}
                    style={{ borderColor: isSelected ? color : undefined }}>
                    <div className="flex items-center justify-between gap-2 mb-1">
                      <span className="text-[12px] font-medium text-zinc-200">
                        <span className={p.bias === "bullish" ? "text-emerald-400" : "text-red-400"}>{p.bias === "bullish" ? "▲" : "▼"}</span> {p.name}
                        {outcome && <span className={`font-normal ${OUTCOME_TEXT[outcome].cls}`}> · {OUTCOME_TEXT[outcome].text}</span>}
                      </span>
                      <StatusBadge status={status} />
                    </div>
                    {phase === "formando" && p.entry != null && (
                      <div className="text-[10px] text-amber-200/80 leading-snug mb-1">
                        Si rompe ${fmt(p.entry)} apunta {p.bias === "bullish" ? "hacia arriba" : "hacia abajo"}{p.target != null ? `, a $${fmt(p.target)}` : ""}.
                      </div>
                    )}
                    <div className="text-[10px] text-zinc-500 leading-snug tabular-nums mb-1.5">
                      {stats ? `Medido: ${formatStats(stats)}` : "Sin casos medidos: no hay evidencia de que anticipe algo."}
                      {lv && <div className="text-zinc-600 mt-0.5">{formatLive(lv)}</div>}
                    </div>
                    <div className="flex gap-4 text-[10px] tabular-nums text-zinc-500">
                      {p.entry != null && <span>Entrada <span className="text-zinc-200">${fmt(p.entry)}</span></span>}
                      {p.stop != null && <span>Stop <span className="text-red-400">${fmt(p.stop)}</span></span>}
                      {p.target != null && <span>Objetivo <span className="text-emerald-400">${fmt(p.target)}</span></span>}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}

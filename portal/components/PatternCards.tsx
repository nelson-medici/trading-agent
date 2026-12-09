"use client";
/** Tarjetas del botón "Patrones": cada dibujo con sus niveles y lo que rindió cuando se midió. */
import type { ChartPattern } from "@/lib/chartPatterns";
import { STATUS_COLOR, SCOPE_NOTE, formatStats, formatLive, liveKey, type EvidenceStatus, type UnitStats, type LiveIndex } from "@/lib/evidence";
import { StatusBadge } from "@/components/AnalysisPanel";

export interface DrawnPattern {
  id: string;
  p: ChartPattern;
  status: EvidenceStatus;
  stats: UnitStats | null;
}

const fmt = (v: number) => v.toLocaleString("en", { maximumSignificantDigits: 6 });

interface Props {
  patterns: DrawnPattern[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  hiddenOld: number;
  includeOld: boolean;
  onToggleOld: () => void;
  onClear: () => void;
  live?: LiveIndex;
  inScope?: boolean;
}

export default function PatternCards({ patterns, selectedId, onSelect, hiddenOld, includeOld, onToggleOld, onClear, live, inScope = true }: Props) {
  return (
    <div className="border border-zinc-800 bg-zinc-950 p-3">
      <div className="flex items-center justify-between mb-2 gap-3">
        <span className="text-[10px] uppercase tracking-wider text-zinc-400">
          Patrones {includeOld ? "en pantalla" : "vigentes"} · {patterns.length}
        </span>
        <div className="flex items-center gap-3 text-[9px] uppercase tracking-wider">
          {(hiddenOld > 0 || includeOld) && (
            <button onClick={onToggleOld} className="text-zinc-500 hover:text-zinc-200">
              {includeOld ? "solo vigentes" : `ver ${hiddenOld} antiguos`}
            </button>
          )}
          <button onClick={onClear} className="text-zinc-600 hover:text-zinc-300">limpiar</button>
        </div>
      </div>
      {!inScope && patterns.length > 0 && <div className="text-[10px] text-amber-200/70 leading-snug mb-2">{SCOPE_NOTE}</div>}
      {patterns.length === 0 ? (
        <div className="text-[11px] text-zinc-600 py-1">
          No hay patrones chartistas vigentes en las últimas velas.
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
          {patterns.map(({ id, p, status, stats }) => {
            const isSelected = selectedId === id;
            const isOther = selectedId != null && !isSelected;
            const lv = live?.[liveKey(p.name, p.bias)];
            return (
              <div key={id} onClick={() => onSelect(isSelected ? null : id)}
                title="Click para ver entrada, stop y objetivo en el gráfico"
                className={`border px-3 py-2 cursor-pointer transition-opacity ${isOther ? "opacity-40" : ""}`}
                style={{ borderColor: isSelected ? STATUS_COLOR[status] : "#27272a" }}>
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="text-[12px] font-medium text-zinc-200">
                    {p.bias === "bullish" ? "▲" : "▼"} {p.name}
                    <span className="text-zinc-600 font-normal"> · {p.status === "confirmed" ? "confirmado" : "en formación"}</span>
                  </span>
                  <StatusBadge status={status} />
                </div>
                <div className="text-[10px] text-zinc-500 leading-snug tabular-nums mb-1.5">
                  {stats ? `${p.status === "confirmed" ? "" : "Cuando se confirma: "}${formatStats(stats)}` : "Sin casos medidos: no hay evidencia de que anticipe algo."}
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
      )}
    </div>
  );
}

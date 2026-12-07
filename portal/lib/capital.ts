// Capital por pool: separa aportes externos de transferencias internas a Savings.
// Una fila de capital_events es transferencia interna si sus notes contienen "[savings_split ".

export interface CapitalEvent {
  pool: string;
  event_type: string;
  amount_usd: number | string;
  notes: string | null;
}

export const PAGE_SIZE = 1000;
export const isInternalTransfer = (e: Pick<CapitalEvent, "notes">) =>
  (e.notes ?? "").includes("[savings_split ");

const signed = (e: CapitalEvent) =>
  (e.event_type === "deposit" ? 1 : -1) * Number(e.amount_usd);

/** Lee TODAS las filas paginando de a 1000 (PostgREST corta en 1000 en silencio). */
export async function fetchAllRows<T>(
  build: (from: number, to: number) => PromiseLike<{ data: T[] | null; error: unknown }>,
): Promise<T[]> {
  const out: T[] = [];
  for (let from = 0; ; from += PAGE_SIZE) {
    const { data, error } = await build(from, from + PAGE_SIZE - 1);
    if (error) throw error;
    const rows = data ?? [];
    out.push(...rows);
    if (rows.length < PAGE_SIZE) return out;
  }
}

export interface PoolCapital {
  /** Σ(deposit − withdrawal) de filas NO internas */
  externalNet: number;
  /** Σ retiros internos hacia Savings desde este pool */
  transferredToSavings: number;
  hasEvents: boolean;
}

export function poolCapital(events: CapitalEvent[], pool: string): PoolCapital {
  let externalNet = 0, transferred = 0, hasEvents = false;
  for (const e of events) {
    if (e.pool !== pool) continue;
    hasEvents = true;
    if (isInternalTransfer(e)) {
      if (e.event_type === "withdrawal") transferred += Number(e.amount_usd);
    } else {
      externalNet += signed(e);
    }
  }
  return { externalNet, transferredToSavings: transferred, hasEvents };
}

/** pnl = equity + transferido a Savings − capital externo neto. Savings no es vertical de trading. */
export function poolPnl(pool: string, equity: number, cap: PoolCapital, fallbackInitial: number) {
  if (pool === "savings") return { pnl: 0, pnlPct: 0 };
  const base = cap.hasEvents && cap.externalNet > 0 ? cap.externalNet : fallbackInitial;
  const pnl = equity + cap.transferredToSavings - base;
  return { pnl, pnlPct: base > 0 ? pnl / base : 0 };
}

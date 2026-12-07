"""
Regla contable de Savings (sistema SIMULADO).

Savings recibe automáticamente el 40 % de la ganancia NETA realizada de cada operación
rentable de todas las verticales operativas (cualquier pool distinto de "savings"). El 60 %
queda en la vertical de origen. Pérdidas, pnl = 0 y ganancias no realizadas no transfieren.
Cada transferencia es una redistribución interna (retiro del origen + depósito en savings):
no cambia el patrimonio consolidado ni cuenta como rentabilidad.

Este módulo es el ÚNICO lugar que crea transferencias hacia Savings. La idempotencia va en
`capital_events.notes` con la marca `[savings_split v1 trade=<uuid>]` (sin migración).
Los retiros de Savings son solo decisión explícita (manual desde el portal), nunca automáticos.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Iterable, Optional

import structlog

log = structlog.get_logger()

SAVINGS_POOL = "savings"
SAVINGS_SPLIT_PCT = Decimal("0.40")  # política del proyecto, no parámetro tuneable
SPLIT_TAG_VERSION = "v1"
_QUANT = Decimal("0.000001")
_KEY_RE = re.compile(r"\[savings_split " + re.escape(SPLIT_TAG_VERSION) + r" trade=([^\]\s]+)\]")
PAGE_SIZE = 1000
BACKFILL_GRACE = timedelta(minutes=10)
LEDGER_CUTOVER_KEY = "accounting.ledger_two_sided_fees_since"


# ============================================================
# Funciones puras
# ============================================================

def _to_decimal(x: Any) -> Optional[Decimal]:
    """Convierte a Decimal; None si es None, no numérico, NaN o infinito."""
    if x is None:
        return None
    try:
        d = x if isinstance(x, Decimal) else Decimal(str(x))
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def split_amount(pnl_usd: Any) -> Decimal:
    """40 % de la ganancia neta (redondeo half-even a 6 decimales). 0 si pnl <= 0, None o NaN."""
    pnl = _to_decimal(pnl_usd)
    if pnl is None or pnl <= 0:
        return Decimal("0")
    return (pnl * SAVINGS_SPLIT_PCT).quantize(_QUANT, rounding=ROUND_HALF_EVEN)


def entry_commission_from_exit(exit_comm: Any, entry_price: Any, exit_price: Any) -> float:
    """Comisión de entrada estimada con la misma tasa por punta que la de salida:
    exit_comm * entry / exit. 0 si exit_price <= 0, comisión <= 0 o datos inválidos."""
    try:
        c, en, ex = float(exit_comm), float(entry_price), float(exit_price)
    except (TypeError, ValueError):
        return 0.0
    if not (math.isfinite(c) and math.isfinite(en) and math.isfinite(ex)):
        return 0.0
    if ex <= 0 or c <= 0 or en <= 0:
        return 0.0
    return c * en / ex


def split_base(trade: dict, ledger_cutover: Optional[datetime]) -> Optional[Decimal]:
    """Base neta (de ambas comisiones) sobre la que se calcula el 40 %.

    Fila legada (exit_at < corte) que no es del scalper: su pnl_usd solo descuenta la comisión
    de salida, así que se resta además la de entrada estimada. Cualquier otra fila ya es neta.
    None si pnl_usd no es numérico.
    """
    pnl = _to_decimal(trade.get("pnl_usd"))
    if pnl is None:
        return None
    if ledger_cutover is None:
        return pnl
    name = str(trade.get("strategy_name") or "")
    if name.startswith("scalper") or _parse_ts(trade.get("exit_at")) >= _parse_ts(ledger_cutover):
        return pnl
    exit_comm = _to_decimal(trade.get("commission_usd"))
    if exit_comm is None or exit_comm <= 0:
        return pnl
    entry_comm = entry_commission_from_exit(exit_comm, trade.get("entry_price"), trade.get("exit_price"))
    return pnl - Decimal(str(entry_comm))


def split_key(trade_id: Any) -> str:
    return f"[savings_split {SPLIT_TAG_VERSION} trade={trade_id}]"


def parse_split_key(notes: Optional[str]) -> Optional[str]:
    """Devuelve el trade id embebido en notes, o None si no hay marca."""
    if not notes:
        return None
    m = _KEY_RE.search(str(notes))
    return m.group(1) if m else None


def _parse_ts(v: Any) -> datetime:
    """Normaliza datetime/ISO a datetime aware UTC. Vacío → datetime.min (ordena primero)."""
    if v is None or v == "":
        return datetime.min.replace(tzinfo=timezone.utc)
    if isinstance(v, datetime):
        dt = v
    else:
        s = str(v).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def plan_transfers(
    trades: Iterable[dict],
    processed_trade_ids: Iterable[str],
    pool_balances: dict,
    backfill_before: Optional[datetime] = None,
    ledger_cutover: Optional[datetime] = None,
    performed_at: Optional[str] = None,
) -> list[list[dict]]:
    """Plan puro: un PAR [retiro origen, depósito savings] por cada trade ganador sin procesar.

    pool_balances = saldo actual (deposits − withdrawals) por pool; se avanza en una copia
    para calcular balance_after_usd correcto en saldo corrido. Orden determinista (exit_at, id).
    """
    processed = {str(t) for t in processed_trade_ids}
    balances: dict[str, Decimal] = {k: Decimal(str(v)) for k, v in (pool_balances or {}).items()}
    cutoff = _parse_ts(backfill_before) if backfill_before is not None else None

    candidates = []
    for t in trades:
        pool = (t.get("pool") or "").strip() if isinstance(t.get("pool"), str) else ""
        if not pool or pool == SAVINGS_POOL or t.get("id") is None:
            continue
        candidates.append((_parse_ts(t.get("exit_at")), str(t["id"]), pool, t))
    candidates.sort(key=lambda c: (c[0], c[1]))

    plan: list[list[dict]] = []
    seen: set[str] = set()
    for exit_at, tid, pool, t in candidates:
        if tid in processed or tid in seen:
            continue
        net = split_base(t, ledger_cutover)
        amount = split_amount(net)
        if amount <= 0:
            continue
        seen.add(tid)
        key = split_key(tid)
        pnl = net.quantize(_QUANT, rounding=ROUND_HALF_EVEN)
        sym = t.get("symbol") or "?"
        suffix = " · backfill" if (cutoff is not None and exit_at < cutoff) else ""
        base = f"{key} 40% de ganancia neta {pnl} de {sym} ({pool})"
        origin_after = balances.get(pool, Decimal("0")) - amount
        savings_after = balances.get(SAVINGS_POOL, Decimal("0")) + amount
        balances[pool] = origin_after
        balances[SAVINGS_POOL] = savings_after
        wd = {"pool": pool, "event_type": "withdrawal", "amount_usd": float(amount),
              "balance_after_usd": float(origin_after), "notes": f"{base} → savings{suffix}"}
        dp = {"pool": SAVINGS_POOL, "event_type": "deposit", "amount_usd": float(amount),
              "balance_after_usd": float(savings_after), "notes": f"{base} ← {pool}{suffix}"}
        if performed_at:
            wd["performed_at"] = performed_at
            dp["performed_at"] = performed_at
        plan.append([wd, dp])
    return plan


def adjusted_hwm(prev_hwm: float, net_flow_since_prev: float, equity: float) -> float:
    """HWM ajustado por flujos: los depósitos/retiros desplazan el HWM (no son ganancia ni pérdida)."""
    if prev_hwm <= 0:
        return equity
    return max(prev_hwm + net_flow_since_prev, equity)


def flow_adjusted_daily_pnl(equity: float, prev_equity: float, net_flow: float) -> float:
    return equity - prev_equity - net_flow


def replay_hwm(snapshots: list[tuple], events: list[tuple]) -> float:
    """Re-baseline: max_s (equity_s + suma de flujos con ts > ts_s). 0 si no hay snapshots.

    snapshots = [(ts, equity)], events = [(ts, signed_amount)] (+ depósito, − retiro).
    """
    if not snapshots:
        return 0.0
    evs = sorted(((_parse_ts(ts), float(a)) for ts, a in events), key=lambda e: e[0])
    ev_ts = [e[0] for e in evs]
    # suffix[i] = suma de flujos desde el índice i en adelante
    suffix = [0.0] * (len(evs) + 1)
    for i in range(len(evs) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + evs[i][1]
    best = None
    for ts, eq in snapshots:
        v = float(eq) + suffix[bisect_right(ev_ts, _parse_ts(ts))]
        if best is None or v > best:
            best = v
    return best if best is not None else 0.0


# ============================================================
# IO
# ============================================================

async def fetch_all(db, table: str, columns: str, *, order: str = "id",
                    gt: Optional[tuple] = None, gte: Optional[tuple] = None,
                    eq: Optional[tuple] = None) -> list[dict]:
    """Lee TODAS las filas paginando de a 1000 (PostgREST corta en 1000 silenciosamente)."""
    out: list[dict] = []
    start = 0
    while True:
        q = db.client.table(table).select(columns)
        if eq:
            q = q.eq(*eq)
        if gt:
            q = q.gt(*gt)
        if gte:
            q = q.gte(*gte)
        rows = q.order(order).range(start, start + PAGE_SIZE - 1).execute().data or []
        out.extend(rows)
        if len(rows) < PAGE_SIZE:
            return out
        start += PAGE_SIZE


def balances_from_events(events: Iterable[dict]) -> dict[str, Decimal]:
    bal: dict[str, Decimal] = {}
    for e in events:
        pool = e.get("pool")
        amt = _to_decimal(e.get("amount_usd"))
        if not pool or amt is None:
            continue
        sign = 1 if e.get("event_type") == "deposit" else -1
        bal[pool] = bal.get(pool, Decimal("0")) + sign * amt
    return bal


async def ensure_ledger_cutover(db) -> datetime:
    """Devuelve el instante desde el cual trades.pnl_usd es neto de AMBAS comisiones.
    Si la config no existe la crea con el momento actual (idempotente: nunca pisa un valor)."""
    rows = await db.select("config", ["value"], {"key": LEDGER_CUTOVER_KEY})
    if rows and rows[0].get("value"):
        return _parse_ts(rows[0]["value"])
    ts = datetime.now(timezone.utc)
    await db.upsert(
        "config",
        {"key": LEDGER_CUTOVER_KEY, "value": ts.isoformat(), "category": "accounting",
         "description": "Desde este instante trades.pnl_usd es neto de comisión de entrada y salida"},
        on_conflict="key", ignore_duplicates=True,
    )
    # Relee: si otro proceso ganó la carrera, vale su valor
    rows = await db.select("config", ["value"], {"key": LEDGER_CUTOVER_KEY})
    if rows and rows[0].get("value"):
        return _parse_ts(rows[0]["value"])
    return ts


async def reconcile_savings(db, now: Optional[datetime] = None) -> dict:
    """Crea las transferencias pendientes (idempotente). Un insert (2 filas) por transferencia."""
    now = now or datetime.now(timezone.utc)
    backfill_before = now - BACKFILL_GRACE
    try:
        cutover = await ensure_ledger_cutover(db)
    except Exception as e:
        # Sin corte conocido no se puede fijar la base de filas legadas: no transferir este ciclo
        log.error("ledger_cutover_unavailable", error=str(e))
        return {"transfers": 0, "total_usd": 0.0, "by_pool": {}, "skipped": "no_cutover"}
    performed_at = now.astimezone(timezone.utc).isoformat()

    trades = await fetch_all(
        db, "trades",
        "id,pool,pnl_usd,exit_at,symbol,commission_usd,entry_price,exit_price,strategy_name",
        gt=("pnl_usd", 0))
    events = await fetch_all(db, "capital_events", "id,pool,event_type,amount_usd,notes")
    balances = balances_from_events(events)
    processed = {
        k for e in events if e.get("pool") == SAVINGS_POOL
        if (k := parse_split_key(e.get("notes"))) is not None
    }

    summary: dict = {"transfers": 0, "total_usd": 0.0, "by_pool": {}}
    failed: set[str] = set()
    while True:
        plan = plan_transfers(trades, processed | failed, balances, backfill_before,
                              ledger_cutover=cutover, performed_at=performed_at)
        if not plan:
            break
        replan = False
        for pair in plan:
            tid = parse_split_key(pair[0]["notes"])
            try:
                await db.insert("capital_events", pair)
            except Exception as e:
                # El próximo ciclo reintenta. Se re-planifica el resto: los saldos corridos
                # de las filas siguientes no deben contar la transferencia fallida.
                log.error("savings_transfer_failed", trade_id=tid, pool=pair[0]["pool"], error=str(e))
                failed.add(tid)
                replan = True
                break
            balances[pair[0]["pool"]] = Decimal(str(pair[0]["balance_after_usd"]))
            balances[SAVINGS_POOL] = Decimal(str(pair[1]["balance_after_usd"]))
            processed.add(tid)
            amt = pair[0]["amount_usd"]
            summary["transfers"] += 1
            summary["total_usd"] = round(summary["total_usd"] + amt, 6)
            by = summary["by_pool"]
            by[pair[0]["pool"]] = round(by.get(pair[0]["pool"], 0.0) + amt, 6)
        if not replan:
            break

    if summary["transfers"]:
        log.info("savings_reconciled", **summary)
    return summary

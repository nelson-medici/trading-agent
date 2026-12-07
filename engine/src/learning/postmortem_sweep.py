"""
Barrido de postmortems: genera el postmortem de TODA operación cerrada (todas las verticales,
incluido el scalper) que todavía no lo tenga. Es la ÚNICA vía de generación de postmortems.

Idempotente: deduplica por trade_id (columna única en trade_postmortems, migración 020).
Fallos persistentes: un trade que falla MAX_ATTEMPTS veces se omite hasta reiniciar el proceso.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pandas as pd
import structlog

from src.learning import postmortem as _pm

log = structlog.get_logger()

_TIMEFRAMES = [("1m", 1), ("5m", 5), ("15m", 15), ("1h", 60), ("4h", 240), ("1d", 1440)]
_MAX_CANDLES = 480
_PRE, _POST = 30, 10
PAGE_SIZE = 1000  # PostgREST corta en 1000 filas
MAX_ATTEMPTS = 3
_TRADE_COLS = "id,symbol,side,size_units,entry_price,exit_price,pnl_usd,entry_at,exit_at,pool,strategy_name"

# trade_id -> nº de fallos (memoria del proceso; se pierde al reiniciar a propósito)
_FAILED: dict[str, int] = {}


def pick_timeframe(opened_at, closed_at) -> str:
    """Menor timeframe tal que 30 velas + duración + 10 velas entren en <= 480 velas."""
    dur_min = max((pd.to_datetime(closed_at, utc=True) - pd.to_datetime(opened_at, utc=True)).total_seconds() / 60, 0)
    for tf, mins in _TIMEFRAMES:
        if _PRE + dur_min / mins + _POST <= _MAX_CANDLES:
            return tf
    return "1d"


async def _fetch_all(db, table: str, columns: str, *, order: str = "id",
                     gte: tuple | None = None, not_null: str | None = None) -> list[dict]:
    """Lee TODAS las filas paginando de a 1000 (mismo comportamiento que portfolio.savings.fetch_all,
    con filtro opcional not-null para no traer filas históricas sin trade_id)."""
    out: list[dict] = []
    start = 0
    while True:
        q = db.client.table(table).select(columns)
        if not_null:
            q = q.not_.is_(not_null, "null")
        if gte:
            q = q.gte(*gte)
        rows = q.order(order).range(start, start + PAGE_SIZE - 1).execute().data or []
        out.extend(rows)
        if len(rows) < PAGE_SIZE:
            return out
        start += PAGE_SIZE


def _to_pm_trade(t: dict) -> dict:
    return {
        "trade_id": str(t["id"]),
        "symbol": t["symbol"],
        "pool": t.get("pool") or "scalper",
        "side": t.get("side"),
        "size_units": t.get("size_units"),
        "entry_price": t["entry_price"],
        "exit_price": t["exit_price"],
        "pnl_usd": t.get("pnl_usd") or 0,
        "opened_at": t["entry_at"],
        "closed_at": t["exit_at"],
        "entry_reason": f"{t.get('side') or ''} {t.get('strategy_name') or ''}".lower(),
        "params": {"timeframe": pick_timeframe(t["entry_at"], t["exit_at"])},
    }


async def run_postmortem_sweep(db, lookback_days: float | None = 3, max_per_run: int = 20) -> dict:
    counts = {"created": 0, "already_done": 0, "skipped_no_data_source": 0, "skipped_persistent_fail": 0,
              "failed": 0, "candidates": 0}

    gte = None
    if lookback_days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        gte = ("exit_at", cutoff.isoformat())
    trades = await _fetch_all(db, "trades", _TRADE_COLS, gte=gte)
    trades = [t for t in trades if t.get("id") and t.get("exit_at") and t.get("entry_at")
              and t.get("entry_price") is not None and t.get("exit_price") is not None]
    trades.sort(key=lambda t: pd.to_datetime(t["exit_at"], utc=True), reverse=True)

    done_rows = await _fetch_all(db, "trade_postmortems", "trade_id", order="trade_id", not_null="trade_id")
    seen = {str(d["trade_id"]) for d in done_rows if d.get("trade_id")}

    missing = []
    for t in trades:
        tid = str(t["id"])
        if tid in seen:
            counts["already_done"] += 1
            continue
        if not str(t.get("symbol", "")).endswith("/USDT"):
            counts["skipped_no_data_source"] += 1
            continue
        if _FAILED.get(tid, 0) >= MAX_ATTEMPTS:
            counts["skipped_persistent_fail"] += 1
            continue
        missing.append(_to_pm_trade(t))
    counts["candidates"] = len(missing)

    for pm_trade in missing[:max_per_run]:
        tid = pm_trade["trade_id"]
        status = "failed"
        try:
            result = await _pm.run_postmortem(db, pm_trade)
            if result is not None:
                status = getattr(result, "save_status", "failed")
        except Exception as e:
            log.warning("postmortem_sweep_trade_failed", symbol=pm_trade["symbol"], error=str(e))
        if status == "saved":
            counts["created"] += 1
        elif status == "duplicate":
            counts["already_done"] += 1
        else:
            counts["failed"] += 1
            _FAILED[tid] = _FAILED.get(tid, 0) + 1
            if _FAILED[tid] >= MAX_ATTEMPTS:
                log.warning("postmortem_sweep_giving_up", trade_id=tid, symbol=pm_trade["symbol"])
        await asyncio.sleep(0.2)
    return counts

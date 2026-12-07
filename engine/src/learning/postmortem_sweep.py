"""
Barrido de postmortems: genera el postmortem de TODA operación cerrada (todas las verticales)
que todavía no lo tenga. Idempotente: deduplica por (symbol, pool, entry, exit).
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
_FETCH_LIMIT = 5000


def pick_timeframe(opened_at, closed_at) -> str:
    """Menor timeframe tal que 30 velas + duración + 10 velas entren en <= 480 velas."""
    dur_min = max((pd.to_datetime(closed_at, utc=True) - pd.to_datetime(opened_at, utc=True)).total_seconds() / 60, 0)
    for tf, mins in _TIMEFRAMES:
        if _PRE + dur_min / mins + _POST <= _MAX_CANDLES:
            return tf
    return "1d"


def _key(symbol, pool, entry, exit_):
    return (symbol, pool, round(float(entry or 0), 8), round(float(exit_ or 0), 8))


def _to_pm_trade(t: dict) -> dict:
    return {
        "symbol": t["symbol"],
        "pool": t.get("pool") or "scalper",
        "entry_price": t["entry_price"],
        "exit_price": t["exit_price"],
        "pnl_usd": t.get("pnl_usd") or 0,
        "opened_at": t["entry_at"],
        "closed_at": t["exit_at"],
        "entry_reason": f"{t.get('side') or ''} {t.get('strategy_name') or ''}".lower(),
        "params": {"timeframe": pick_timeframe(t["entry_at"], t["exit_at"])},
    }


async def run_postmortem_sweep(db, lookback_days: float | None = 3, max_per_run: int = 20) -> dict:
    counts = {"created": 0, "already_done": 0, "skipped_no_data_source": 0, "failed": 0, "candidates": 0}

    trades = await db.select("trades", order_by="-exit_at", limit=_FETCH_LIMIT)
    trades = [t for t in trades if t.get("exit_at") and t.get("entry_at")
              and t.get("entry_price") is not None and t.get("exit_price") is not None]
    if lookback_days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        trades = [t for t in trades if pd.to_datetime(t["exit_at"], utc=True) >= cutoff]
    trades.sort(key=lambda t: pd.to_datetime(t["exit_at"], utc=True), reverse=True)

    done_rows = await db.select(
        "trade_postmortems", ["symbol", "pool", "actual_entry", "actual_exit"], limit=_FETCH_LIMIT)
    seen = {_key(d["symbol"], d.get("pool"), d["actual_entry"], d["actual_exit"]) for d in done_rows}

    missing = []
    for t in trades:
        if not str(t.get("symbol", "")).endswith("/USDT"):
            counts["skipped_no_data_source"] += 1
            continue
        pm_trade = _to_pm_trade(t)
        key = _key(pm_trade["symbol"], pm_trade["pool"], t["entry_price"], t["exit_price"])
        if key in seen:
            counts["already_done"] += 1
            continue
        seen.add(key)  # evita duplicados dentro del mismo barrido
        missing.append(pm_trade)
    counts["candidates"] = len(missing)

    for pm_trade in missing[:max_per_run]:
        try:
            result = await _pm.run_postmortem(db, pm_trade)
            if result is None:
                counts["failed"] += 1
            else:
                counts["created"] += 1
        except Exception as e:
            counts["failed"] += 1
            log.warning("postmortem_sweep_trade_failed", symbol=pm_trade["symbol"], error=str(e))
        await asyncio.sleep(0.2)
    return counts

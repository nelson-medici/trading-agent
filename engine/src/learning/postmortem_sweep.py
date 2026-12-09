"""
Barrido de postmortems: genera el postmortem de TODA operación cerrada (todas las verticales,
incluido el scalper y Equities, con velas de la tabla ohlcv) que todavía no lo tenga. El scalper además genera el suyo inline al cerrar (con trade_id); el barrido cubre lo que falte.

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
# Acciones/ETFs: el postmortem lee la tabla ohlcv, donde el motor solo ingesta 15m y 1h (pools.equities)
_EQUITY_TIMEFRAMES = [("15m", 15), ("1h", 60)]
_MAX_CANDLES = 480
_PRE, _POST = 30, 10
PAGE_SIZE = 1000  # PostgREST corta en 1000 filas
MAX_ATTEMPTS = 3
_TRADE_COLS = "id,symbol,side,size_units,entry_price,exit_price,pnl_usd,entry_at,exit_at,pool,strategy_name"

# trade_id -> nº de fallos (memoria del proceso; se pierde al reiniciar a propósito)
_FAILED: dict[str, int] = {}

# Evita que el backfill de arranque y la corrida periódica se solapen
_SWEEP_LOCK = asyncio.Lock()


def pick_timeframe(opened_at, closed_at, timeframes=None) -> str:
    """Menor timeframe tal que 30 velas + duración + 10 velas entren en <= 480 velas."""
    tfs = timeframes or _TIMEFRAMES
    dur_min = max((pd.to_datetime(closed_at, utc=True) - pd.to_datetime(opened_at, utc=True)).total_seconds() / 60, 0)
    for tf, mins in tfs:
        if _PRE + dur_min / mins + _POST <= _MAX_CANDLES:
            return tf
    return tfs[-1][0]


def _is_equity(symbol) -> bool:
    """Acciones y ETFs se escriben sin barra ('AAPL', 'SPY'); cripto lleva barra ('BTC/USDT')."""
    s = str(symbol or "").strip()
    return bool(s) and "/" not in s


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
        "pool": t.get("pool") or "unknown",
        "side": t.get("side"),
        "size_units": t.get("size_units"),
        "entry_price": t["entry_price"],
        "exit_price": t["exit_price"],
        "pnl_usd": t.get("pnl_usd") or 0,
        "opened_at": t["entry_at"],
        "closed_at": t["exit_at"],
        "entry_reason": f"{t.get('side') or ''} {t.get('strategy_name') or ''}".lower(),
        "params": {"timeframe": pick_timeframe(
            t["entry_at"], t["exit_at"], _EQUITY_TIMEFRAMES if _is_equity(t["symbol"]) else None)},
    }


def _is_scalper(t: dict) -> bool:
    return str(t.get("strategy_name") or "").startswith("scalper") or t.get("pool") == "scalper"


def _same_instant(a, b, tol_s: float = 5.0) -> bool:
    try:
        return abs((pd.to_datetime(a, utc=True) - pd.to_datetime(b, utc=True)).total_seconds()) <= tol_s
    except Exception:
        return False


def _enrich_scalper(db, t: dict, pm_trade: dict) -> dict:
    """Si hay un scalper_trades equivalente (mismo symbol, entry_price redondeado a 8 y closed_at ±5 s),
    usa su entry_reason y el params.timeframe de su sesión. Lecturas acotadas por symbol."""
    try:
        rows = (db.client.table("scalper_trades")
                .select("id,session_id,symbol,entry_price,closed_at,entry_reason")
                .eq("symbol", t["symbol"]).eq("status", "closed").execute().data or [])
        ep = round(float(t["entry_price"]), 8)
        match = next((r for r in rows if r.get("entry_price") is not None
                      and round(float(r["entry_price"]), 8) == ep
                      and r.get("closed_at") and _same_instant(r["closed_at"], t["exit_at"])), None)
        if not match:
            return pm_trade
        out = dict(pm_trade)
        if match.get("entry_reason"):
            out["entry_reason"] = match["entry_reason"]
        if match.get("session_id"):
            sess = (db.client.table("scalper_sessions").select("id,params")
                    .eq("id", match["session_id"]).execute().data or [])
            tf = ((sess[0].get("params") or {}).get("timeframe") if sess else None)
            if tf:
                out["params"] = {**(pm_trade.get("params") or {}), "timeframe": tf}
        return out
    except Exception as e:
        log.warning("postmortem_sweep_scalper_enrich_failed", trade_id=str(t.get("id")), error=str(e))
        return pm_trade


async def run_postmortem_sweep(db, lookback_days: float | None = 3, max_per_run: int = 20,
                               wait_for_lock: bool = True) -> dict:
    """wait_for_lock=False: si otro barrido está en curso, se saltea (corrida periódica)."""
    if not wait_for_lock and _SWEEP_LOCK.locked():
        log.info("postmortem_sweep_skipped_busy")
        return {"skipped_busy": True}
    async with _SWEEP_LOCK:
        return await _run_sweep(db, lookback_days, max_per_run)


async def _run_sweep(db, lookback_days, max_per_run) -> dict:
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
        if not (str(t.get("symbol", "")).endswith("/USDT") or _is_equity(t.get("symbol"))):
            counts["skipped_no_data_source"] += 1
            continue
        if _FAILED.get(tid, 0) >= MAX_ATTEMPTS:
            counts["skipped_persistent_fail"] += 1
            continue
        pm_trade = _to_pm_trade(t)
        if _is_scalper(t) and len(missing) < max_per_run:  # solo los que se procesarán (lecturas acotadas)
            pm_trade = _enrich_scalper(db, t, pm_trade)
        missing.append(pm_trade)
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

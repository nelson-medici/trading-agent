"""
Prediction Evaluator: revisa predicciones pendientes cuya ventana de evaluación
venció y registra qué pasó realmente.

Corre cada 15 min como job del scheduler.
"""
import structlog
import pandas as pd
from datetime import datetime, timezone

log = structlog.get_logger()

PENDING_SCAN = 1000  # tope de filas por consulta de PostgREST
EVAL_BATCH = 200


async def evaluate_predictions() -> int:
    """
    Evalúa predicciones pendientes cuya ventana expiró.
    Returns: number of predictions evaluated.
    """
    from src.core.db import get_db
    db = get_db()
    now = datetime.now(timezone.utc)

    try:
        pending = await _due_predictions(db, now)
    except Exception as e:
        log.error("prediction_eval_fetch_failed", error=str(e))
        return 0

    if not pending:
        return 0

    evaluated = 0
    for pred in pending:
        try:
            n = await _evaluate_one(db, pred, now)
            evaluated += n
        except Exception as e:
            log.error("prediction_eval_row_failed", id=pred.get("id"), error=str(e))

    if evaluated:
        log.info("predictions_evaluated", count=evaluated)
    return evaluated


async def _due_predictions(db, now) -> list[dict]:
    """Pendientes ya vencidas, primero las que vencieron antes (hasta EVAL_BATCH).

    Antes se leían las 200 pendientes MÁS VIEJAS, vencidas o no: los pronósticos de 30/90/365 días se
    acumulan y, al llegar a 200, ninguna predicción nueva se habría evaluado. Ahora se listan todas con
    columnas livianas (ventana corta primero, así las largas nunca desplazan a las cortas) y solo se lee
    completa la fila vencida. No cambia cómo se califica cada predicción."""
    rows = await db.select("predictions", ["id", "predicted_at", "eval_window_hours"], {"status": "pending"},
                           order_by="eval_window_hours", limit=PENDING_SCAN)
    if len(rows) >= PENDING_SCAN:
        log.warning("prediction_eval_scan_full", limit=PENDING_SCAN)
    due = []
    for r in rows:
        window = r.get("eval_window_hours")
        end = pd.to_datetime(r["predicted_at"], utc=True) + pd.Timedelta(hours=float(4 if window is None else window))
        if end <= now:
            due.append((end, r["id"]))
    due.sort(key=lambda x: x[0])
    out: list[dict] = []
    for _, pid in due[:EVAL_BATCH]:
        out.extend(await db.select("predictions", None, {"id": pid, "status": "pending"}, limit=1))
    return out


async def _evaluate_one(db, pred: dict, now) -> int:
    """Evaluate a single prediction. Returns 1 if it was resolved, 0 if still open."""
    predicted_at = pd.to_datetime(pred["predicted_at"], utc=True).to_pydatetime()
    window_hours = float(pred.get("eval_window_hours", 4))

    # Check if eval window has passed
    elapsed_hours = (now - predicted_at).total_seconds() / 3600
    if elapsed_hours < window_hours:
        return 0

    symbol = pred["symbol"]
    price_at_pred = float(pred["price_at_prediction"])
    bias = pred["bias"]

    # Modo terminal (pronósticos de horizonte): se juzga por el precio AL VENCER, no por el camino.
    # Cambio de instrumento 2026-12-03: solo aplica a predicciones con context.eval_mode == "terminal";
    # las demás se siguen calificando exactamente igual que antes.
    ctx = pred.get("context") or {}
    if isinstance(ctx, dict) and ctx.get("eval_mode") == "terminal":
        return await _evaluate_terminal(db, pred, now, symbol, price_at_pred, bias, window_hours, ctx)

    # Get price data for the prediction's own evaluation window
    win_start = predicted_at
    win_end = predicted_at + pd.Timedelta(hours=window_hours)
    try:
        candles = await _window_candles(db, symbol, win_start, win_end)
    except Exception as e:
        log.error("prediction_eval_candles_failed", error=str(e), symbol=symbol)
        return 0

    if not candles:
        # No data — mark as expired
        await _update_prediction(db, pred["id"], {
            "status": "expired",
            "eval_at": now.isoformat(),
            "notes": (pred.get("notes") or "") + " | sin datos OHLCV para evaluar",
        })
        return 1

    # Filter candles within the evaluation window
    window_candles = []
    for c in candles:
        c_time = pd.to_datetime(c["ts"], utc=True).to_pydatetime()
        if c_time >= predicted_at and c_time <= predicted_at + pd.Timedelta(hours=window_hours):
            window_candles.append(c)

    if not window_candles:
        await _update_prediction(db, pred["id"], {
            "status": "expired",
            "eval_at": now.isoformat(),
            "notes": (pred.get("notes") or "") + " | sin velas en la ventana de evaluación",
        })
        return 1

    # Calculate actual results
    high_after = max(float(c["high"]) for c in window_candles)
    low_after = min(float(c["low"]) for c in window_candles)
    last_close = float(window_candles[0]["close"])  # most recent (ordered desc)
    actual_move_pct = ((last_close - price_at_pred) / price_at_pred) * 100

    # Check if target/stop were hit
    expected_target = float(pred["expected_target"]) if pred.get("expected_target") else None
    expected_stop = float(pred["expected_stop"]) if pred.get("expected_stop") else None

    hit_target = expected_target is not None and high_after >= expected_target if bias == "bullish" else (
        expected_target is not None and low_after <= expected_target if bias == "bearish" else False
    )
    hit_stop = expected_stop is not None and low_after <= expected_stop if bias == "bullish" else (
        expected_stop is not None and high_after >= expected_stop if bias == "bearish" else False
    )

    # Find when target/stop were hit
    target_hit_at = None
    stop_hit_at = None
    for c in sorted(window_candles, key=lambda x: x["ts"]):
        c_time = pd.to_datetime(c["ts"], utc=True).to_pydatetime()
        if hit_target and target_hit_at is None:
            if bias == "bullish" and float(c["high"]) >= expected_target:
                target_hit_at = c_time
            elif bias == "bearish" and float(c["low"]) <= expected_target:
                target_hit_at = c_time
        if hit_stop and stop_hit_at is None:
            if bias == "bullish" and float(c["low"]) <= expected_stop:
                stop_hit_at = c_time
            elif bias == "bearish" and float(c["high"]) >= expected_stop:
                stop_hit_at = c_time

    # Determine outcome
    if hit_target and not hit_stop:
        status = "correct"
    elif hit_stop and not hit_target:
        status = "wrong"
    elif hit_target and hit_stop:
        # Both hit — which came first?
        if target_hit_at and stop_hit_at:
            status = "correct" if target_hit_at < stop_hit_at else "wrong"
        else:
            status = "partial"
    else:
        # Neither hit — judge by direction
        if bias == "bullish":
            status = "correct" if actual_move_pct > 0.5 else ("wrong" if actual_move_pct < -0.5 else "partial")
        elif bias == "bearish":
            status = "correct" if actual_move_pct < -0.5 else ("wrong" if actual_move_pct > 0.5 else "partial")
        else:
            status = "partial"

    update = {
        "status": status,
        "eval_at": now.isoformat(),
        "price_at_eval": last_close,
        "actual_move_pct": actual_move_pct,
        "high_after": high_after,
        "low_after": low_after,
        "hit_target": hit_target,
        "hit_stop": hit_stop,
        "target_hit_at": target_hit_at.isoformat() if target_hit_at else None,
        "stop_hit_at": stop_hit_at.isoformat() if stop_hit_at else None,
    }
    await _update_prediction(db, pred["id"], update)
    log.info("prediction_evaluated", symbol=symbol, bias=bias,
             confidence=pred.get("confidence"), status=status,
             actual_move_pct=round(actual_move_pct, 2))
    return 1


def judge_terminal(bias: str, price_at_pred: float, final_price: float, interval80: list | None) -> tuple[str, bool | None]:
    """(status, dentro_del_intervalo). Acierto = el precio final queda del lado previsto.
    Una variación de menos de 0,5 % en cualquier sentido se considera empate (partial)."""
    move = final_price / price_at_pred - 1
    if abs(move) < 0.005:
        status = "partial"
    elif bias == "bullish":
        status = "correct" if move > 0 else "wrong"
    elif bias == "bearish":
        status = "correct" if move < 0 else "wrong"
    else:
        status = "partial"
    inside = None
    if interval80 and len(interval80) == 2:
        inside = bool(interval80[0] <= final_price / price_at_pred <= interval80[1])
    return status, inside


async def _evaluate_terminal(db, pred: dict, now, symbol: str, price_at_pred: float, bias: str,
                             window_hours: float, ctx: dict) -> int:
    predicted_at = pd.to_datetime(pred["predicted_at"], utc=True).to_pydatetime()
    win_end = predicted_at + pd.Timedelta(hours=window_hours)
    # Último cierre de 1h anterior o igual al vencimiento (la DB se rellena por ingesta horaria).
    res = (
        db.client.table("ohlcv").select("ts,close")
        .eq("symbol", symbol).eq("timeframe", "1h")
        .lte("ts", win_end.isoformat()).gte("ts", (win_end - pd.Timedelta(hours=72)).isoformat())
        .order("ts", desc=True).limit(1).execute()
    )
    rows = res.data or []
    if not rows:
        await _update_prediction(db, pred["id"], {
            "status": "expired", "eval_at": now.isoformat(),
            "notes": (pred.get("notes") or "") + " | sin cierre disponible al vencimiento",
        })
        return 1
    final_price = float(rows[0]["close"])
    status, inside = judge_terminal(bias, price_at_pred, final_price, ctx.get("interval80"))
    actual_move_pct = (final_price / price_at_pred - 1) * 100
    await _update_prediction(db, pred["id"], {
        "status": status, "eval_at": now.isoformat(), "price_at_eval": final_price,
        "actual_move_pct": actual_move_pct,
        "notes": (pred.get("notes") or "") + f" | terminal: x{final_price / price_at_pred:.3f}"
                 + ("" if inside is None else (" dentro del 80%" if inside else " FUERA del 80%")),
    })
    log.info("prediction_evaluated_terminal", symbol=symbol, bias=bias, status=status,
             horizon_h=window_hours, mult=round(final_price / price_at_pred, 3), inside80=inside)
    return 1


async def _update_prediction(db, pred_id: str, data: dict) -> None:
    try:
        await db.update("predictions", data, {"id": pred_id})
    except Exception as e:
        log.error("prediction_update_failed", error=str(e), id=pred_id)


async def _window_candles(db, symbol: str, start, end) -> list[dict]:
    """1h candles inside [start, end], newest first. DB first, Binance public API as fallback
    (the DB has holes whenever the engine was off)."""
    res = (
        db.client.table("ohlcv").select("ts,high,low,close")
        .eq("symbol", symbol).eq("timeframe", "1h")
        .gte("ts", start.isoformat()).lte("ts", end.isoformat())
        .order("ts", desc=True).execute()
    )
    rows = res.data or []
    if rows or "/" not in symbol:  # equities have no Binance fallback
        return rows
    try:
        import aiohttp
        url = "https://api.binance.com/api/v3/klines"
        params = {"symbol": symbol.replace("/", ""), "interval": "1h",
                  "startTime": int(start.timestamp() * 1000), "endTime": int(end.timestamp() * 1000), "limit": 50}
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
        out = [{"ts": pd.Timestamp(k[0], unit="ms", tz="UTC").isoformat(),
                "high": float(k[2]), "low": float(k[3]), "close": float(k[4])} for k in data]
        return list(reversed(out))
    except Exception as e:
        log.warning("prediction_eval_binance_fallback_failed", symbol=symbol, error=str(e))
        return []

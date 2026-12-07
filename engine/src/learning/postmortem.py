"""
Postmortem Engine — análisis profundo de cada trade cerrado.

Para cada trade responde:
  - ¿Dónde debería haber entrado? (entry óptimo)
  - ¿Cuánto habría ganado? (PnL potencial)
  - ¿Qué señales existían en el punto óptimo? (señales no vistas)
  - ¿Por qué no las vimos? (gap de detección)
  - ¿Qué patrón confirma un trade ganador? (patrón replicable)

Corre automáticamente al cerrar cada trade.
Resultados en tabla `trade_postmortems`.
"""
import numpy as np
import pandas as pd
import structlog
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field, asdict

log = structlog.get_logger()

_TF_DELTA = {
    "1m": timedelta(minutes=1), "5m": timedelta(minutes=5), "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1), "4h": timedelta(hours=4), "1d": timedelta(days=1),
}


@dataclass
class PostmortemResult:
    """Resultado del postmortem de un trade."""
    trade_symbol: str
    trade_pool: str
    is_win: bool

    # Entry analysis
    actual_entry: float
    actual_exit: float
    actual_pnl: float
    optimal_entry: float
    optimal_entry_time: str
    optimal_exit: float          # max favorable price in the period
    potential_pnl: float         # what we could have made
    entry_delay_minutes: float   # how late we entered vs optimal
    pnl_improvement: float       # potential_pnl - actual_pnl

    # Signals at optimal entry point
    signals_at_optimal: list     # signals that existed at the optimal entry
    missed_signals: list         # signals we had the data for but didn't detect

    # Pattern fingerprint (for similarity matching later)
    pattern_fingerprint: dict

    # For winners: how much was left on the table
    max_favorable_price: float
    captured_pct: float          # % of the move we captured

    # Actionable insight
    lesson: str                  # one-line summary of what to learn
    suggested_rule: dict | None  # IF/THEN rule suggestion

    # Resultado de la persistencia: "saved" | "duplicate" (violación de unicidad) | "failed"
    save_status: str = "failed"


async def run_postmortem(db, trade: dict) -> PostmortemResult | None:
    """
    Run deep postmortem analysis on a closed trade.
    Fetches candles for the trade's time window and finds optimal entry.
    """
    symbol = trade.get("symbol", "")
    pool = trade.get("pool", "scalper")
    entry_price = float(trade.get("entry_price", 0))
    exit_price = float(trade.get("exit_price", 0))
    pnl = float(trade.get("pnl_usd", 0))
    is_win = pnl > 0
    entry_reason = trade.get("entry_reason", "")
    side = trade.get("side")
    if side:  # side explícito manda; el texto solo es fallback cuando no viene side
        is_short = str(side).strip().upper() == "SHORT"
    else:
        is_short = "short" in (entry_reason or "").lower()
    trade_id = trade.get("trade_id")

    opened_at = trade.get("opened_at") or trade.get("entry_at")
    closed_at = trade.get("closed_at") or trade.get("exit_at")
    if not opened_at or not closed_at:
        return None

    opened_dt = pd.to_datetime(opened_at, utc=True)
    closed_dt = pd.to_datetime(closed_at, utc=True)

    # Timeframe: params.timeframe si viene (cualquier pool); default 1m
    params = trade.get("params") or {}
    tf = params.get("timeframe") or "1m"

    # Ventana: 30 velas antes de la entrada hasta 10 velas después del cierre
    # (para 1m: 30 min y 10 min, igual que siempre)
    tf_delta = _TF_DELTA.get(tf, timedelta(minutes=1))
    lookback_start = opened_dt - 30 * tf_delta
    lookafter_end = closed_dt + 10 * tf_delta

    try:
        df = None
        if str(symbol).endswith("/USDT"):
            # Misma fuente que la tabla ohlcv (Binance): ir directo y no leer ohlcv (egress)
            df = await _fetch_binance_candles(symbol, tf, lookback_start, lookafter_end)
        else:
            rows = await db.select(
                "ohlcv",
                filters={"symbol": symbol, "timeframe": tf},
                order_by="-ts",  # las más recientes; ascendente traía las 500 más viejas
                limit=500,
            )
            if rows:
                odf = pd.DataFrame(rows)
                odf["ts"] = pd.to_datetime(odf["ts"], utc=True)
                for c in ("open", "high", "low", "close", "volume"):
                    if c in odf.columns:
                        odf[c] = pd.to_numeric(odf[c])
                odf = odf.sort_values("ts")
                df = odf[(odf["ts"] >= lookback_start) & (odf["ts"] <= lookafter_end)].reset_index(drop=True)
        if df is None or len(df) < 10:
            log.debug("postmortem_no_candles", symbol=symbol)
            return None
    except Exception as e:
        log.warning("postmortem_fetch_fail", symbol=symbol, error=str(e))
        return None

    # ── Find optimal entry ──
    closes = df["close"].values
    highs = df["high"].values
    lows = df["low"].values
    volumes = df["volume"].values
    times = df["ts"].values

    if is_short:
        # For shorts: optimal entry is the HIGHEST point before the drop
        optimal_idx = int(np.argmax(highs))
        optimal_entry = float(highs[optimal_idx])
        # Best exit is the lowest point after optimal entry
        if optimal_idx < len(lows) - 1:
            post_entry = lows[optimal_idx:]
            optimal_exit_idx = optimal_idx + int(np.argmin(post_entry))
            optimal_exit = float(lows[optimal_exit_idx])
        else:
            optimal_exit = float(lows[-1])
        max_favorable = float(np.min(lows[optimal_idx:]))
    else:
        # For longs: optimal entry is the LOWEST point before the rise
        # But only look at candles before or near our entry time
        entry_mask = df["ts"] <= opened_dt + timedelta(minutes=2)
        pre_entry_df = df[entry_mask]
        if len(pre_entry_df) < 3:
            pre_entry_df = df.head(len(df) // 2)

        optimal_idx = int(np.argmin(pre_entry_df["low"].values))
        optimal_entry = float(pre_entry_df["low"].values[optimal_idx])

        # Best exit: highest point after optimal entry (global idx)
        global_optimal_idx = pre_entry_df.index[optimal_idx]
        post_entry_highs = df.loc[global_optimal_idx:, "high"].values
        if len(post_entry_highs) > 0:
            optimal_exit = float(np.max(post_entry_highs))
        else:
            optimal_exit = float(np.max(highs))
        max_favorable = optimal_exit

    # Calculate potential PnL with optimal entry
    size = float(trade.get("size_units") or 0)
    if size <= 0:
        # Estimate size from capital
        capital = 80.0  # default
        size = capital / optimal_entry if optimal_entry > 0 else 0

    commission_rate = 0.002  # 0.1% per side × 2
    if is_short:
        potential_pnl = (optimal_entry - optimal_exit) * size - (optimal_entry + optimal_exit) * size * commission_rate / 2
    else:
        potential_pnl = (optimal_exit - optimal_entry) * size - (optimal_entry + optimal_exit) * size * commission_rate / 2

    # Entry delay
    optimal_time = pd.Timestamp(times[optimal_idx])
    if optimal_time.tzinfo is None:  # .values drops the tz → naive vs aware subtraction crashed
        optimal_time = optimal_time.tz_localize("UTC")
    entry_delay = (opened_dt - optimal_time).total_seconds() / 60

    # ── Analyze signals at optimal entry point ──
    signals_at_optimal = _analyze_signals_at_point(df, optimal_idx)
    missed_signals = _find_missed_signals(df, optimal_idx, entry_reason)

    # ── Pattern fingerprint for similarity matching ──
    fingerprint = _compute_fingerprint(df, optimal_idx)

    # ── How much of the move did we capture? ──
    total_move = abs(optimal_exit - optimal_entry) if optimal_entry != optimal_exit else 1
    if is_short:
        captured_move = max(0, entry_price - exit_price)
    else:
        captured_move = max(0, exit_price - entry_price)
    captured_pct = (captured_move / total_move * 100) if total_move > 0 else 0

    # ── Generate lesson ──
    lesson = _generate_lesson(
        is_win=is_win, is_short=is_short,
        entry_price=entry_price, optimal_entry=optimal_entry,
        exit_price=exit_price, optimal_exit=optimal_exit,
        entry_delay=entry_delay, missed_signals=missed_signals,
        captured_pct=captured_pct, pnl=pnl, potential_pnl=potential_pnl,
    )

    # ── Generate rule suggestion ──
    suggested_rule = _suggest_rule(
        is_win=is_win, signals_at_optimal=signals_at_optimal,
        missed_signals=missed_signals, fingerprint=fingerprint,
        entry_delay=entry_delay,
    )

    result = PostmortemResult(
        trade_symbol=symbol,
        trade_pool=pool,
        is_win=is_win,
        actual_entry=entry_price,
        actual_exit=exit_price,
        actual_pnl=pnl,
        optimal_entry=optimal_entry,
        optimal_entry_time=str(optimal_time),
        optimal_exit=optimal_exit,
        potential_pnl=potential_pnl,
        entry_delay_minutes=round(entry_delay, 1),
        pnl_improvement=round(potential_pnl - pnl, 4),
        signals_at_optimal=signals_at_optimal,
        missed_signals=missed_signals,
        pattern_fingerprint=fingerprint,
        max_favorable_price=max_favorable,
        captured_pct=round(captured_pct, 1),
        lesson=lesson,
        suggested_rule=suggested_rule,
    )

    # Save to DB
    row = {
            "symbol": symbol,
            "pool": pool,
            "is_win": is_win,
            "actual_entry": entry_price,
            "actual_exit": exit_price,
            "actual_pnl": pnl,
            "optimal_entry": optimal_entry,
            "optimal_entry_time": str(optimal_time),
            "optimal_exit": optimal_exit,
            "potential_pnl": potential_pnl,
            "entry_delay_minutes": entry_delay,
            "pnl_improvement": potential_pnl - pnl,
            "signals_at_optimal": signals_at_optimal,
            "missed_signals": missed_signals,
            "pattern_fingerprint": fingerprint,
            "max_favorable_price": max_favorable,
            "captured_pct": captured_pct,
            "lesson": lesson,
            "suggested_rule": suggested_rule,
            "ts": datetime.now(timezone.utc).isoformat(),
    }
    if trade_id:
        row["trade_id"] = str(trade_id)
    try:
        await db.insert("trade_postmortems", row)
        result.save_status = "saved"
    except Exception as e:
        if _is_unique_violation(e):
            result.save_status = "duplicate"
            log.info("postmortem_duplicate", symbol=symbol, trade_id=trade_id)
            return result
        result.save_status = "failed"
        log.warning("postmortem_save_fail", error=str(e))
        return result

    log.info("postmortem_complete",
             symbol=symbol, win=is_win,
             actual_pnl=round(pnl, 4),
             potential_pnl=round(potential_pnl, 4),
             improvement=round(potential_pnl - pnl, 4),
             entry_delay_min=round(entry_delay, 1),
             missed=len(missed_signals),
             lesson=lesson[:80])

    return result


def _is_unique_violation(e: Exception) -> bool:
    msg = f"{getattr(e, 'code', '')} {e}".lower()
    return "23505" in msg or "duplicate key" in msg or "unique constraint" in msg or "already exists" in msg


def _analyze_signals_at_point(df: pd.DataFrame, idx: int) -> list[dict]:
    """What signals were present at a specific candle index?"""
    signals = []
    if idx < 5 or idx >= len(df):
        return signals

    closes = pd.to_numeric(df["close"]).values
    highs = pd.to_numeric(df["high"]).values
    lows = pd.to_numeric(df["low"]).values
    volumes = pd.to_numeric(df["volume"]).values

    # Window of data up to this point
    window = closes[:idx + 1]
    vol_window = volumes[:idx + 1]

    # 1. RSI at this point
    if len(window) >= 14:
        delta = np.diff(window[-15:])
        gain = np.mean(delta[delta > 0]) if any(delta > 0) else 0
        loss = -np.mean(delta[delta < 0]) if any(delta < 0) else 0
        rs = gain / loss if loss > 0 else 100
        rsi = 100 - (100 / (1 + rs))
        if rsi < 30:
            signals.append({"type": "rsi_oversold", "value": round(rsi, 1), "strength": "strong"})
        elif rsi > 70:
            signals.append({"type": "rsi_overbought", "value": round(rsi, 1), "strength": "strong"})

    # 2. Volume spike
    if len(vol_window) >= 20:
        avg_vol = np.mean(vol_window[-20:])
        cur_vol = vol_window[-1]
        vol_ratio = cur_vol / avg_vol if avg_vol > 0 else 1
        if vol_ratio >= 2.0:
            signals.append({"type": "volume_spike", "value": round(vol_ratio, 1), "strength": "strong"})
        elif vol_ratio >= 1.5:
            signals.append({"type": "volume_above_avg", "value": round(vol_ratio, 1), "strength": "moderate"})

    # 3. EMA convergence / squeeze
    if len(window) >= 21:
        ema9 = _ema(window, 9)
        ema21 = _ema(window, 21)
        if ema9 is not None and ema21 is not None:
            spread = abs(ema9 - ema21) / ema21 * 100
            if spread < 0.1:
                signals.append({"type": "ema_squeeze", "value": round(spread, 3), "strength": "strong"})
            # Cross
            if len(window) >= 22:
                prev_ema9 = _ema(window[:-1], 9)
                prev_ema21 = _ema(window[:-1], 21)
                if prev_ema9 is not None and prev_ema21 is not None:
                    if prev_ema9 < prev_ema21 and ema9 > ema21:
                        signals.append({"type": "ema_cross_bullish", "strength": "strong"})
                    elif prev_ema9 > prev_ema21 and ema9 < ema21:
                        signals.append({"type": "ema_cross_bearish", "strength": "strong"})

    # 4. Price at support (recent low)
    if len(lows) >= 10:
        recent_low = np.min(lows[max(0, idx - 20):idx])
        price = closes[idx]
        if price > 0 and abs(price - recent_low) / price < 0.003:
            signals.append({"type": "at_support", "value": round(recent_low, 4), "strength": "moderate"})

    # 5. Consolidation (low range last N candles)
    if idx >= 10:
        recent_range = (np.max(highs[idx - 10:idx]) - np.min(lows[idx - 10:idx]))
        avg_range = np.mean(highs[idx - 10:idx] - lows[idx - 10:idx])
        if avg_range > 0 and recent_range / (closes[idx] if closes[idx] > 0 else 1) < 0.005:
            signals.append({"type": "consolidation", "value": round(recent_range, 4), "strength": "strong"})

    # 6. Bullish engulfing or hammer at this candle
    if idx >= 1:
        o, h, l, c = float(df.iloc[idx]["open"]), highs[idx], lows[idx], closes[idx]
        body = abs(c - o)
        lower_wick = min(o, c) - l
        upper_wick = h - max(o, c)
        if body > 0 and lower_wick > body * 2 and c > o:
            signals.append({"type": "hammer", "strength": "moderate"})
        # Engulfing
        prev_o, prev_c = float(df.iloc[idx - 1]["open"]), closes[idx - 1]
        if c > o and prev_c < prev_o and c > prev_o and o < prev_c:
            signals.append({"type": "bullish_engulfing", "strength": "strong"})

    return signals


def _find_missed_signals(df: pd.DataFrame, optimal_idx: int, entry_reason: str) -> list[dict]:
    """What signals existed at optimal entry but we didn't use for our actual entry?"""
    signals_at_opt = _analyze_signals_at_point(df, optimal_idx)
    entry_lower = (entry_reason or "").lower()

    missed = []
    for sig in signals_at_opt:
        sig_type = sig["type"]
        # Check if our entry reason includes this signal type
        already_used = False
        if sig_type == "rsi_oversold" and "rsi" in entry_lower:
            already_used = True
        if sig_type == "volume_spike" and ("vol" in entry_lower or "ruptura" in entry_lower):
            already_used = True
        if sig_type == "ema_squeeze" and ("squeeze" in entry_lower or "consolidat" in entry_lower):
            already_used = True
        if sig_type == "ema_cross_bullish" and "ema" in entry_lower:
            already_used = True
        if sig_type == "consolidation" and ("orb" in entry_lower or "consolidat" in entry_lower):
            already_used = True
        if sig_type == "hammer" and "hammer" in entry_lower:
            already_used = True
        if sig_type == "bullish_engulfing" and "engulf" in entry_lower:
            already_used = True

        if not already_used and sig.get("strength") in ("strong", "moderate"):
            missed.append(sig)

    return missed


def _compute_fingerprint(df: pd.DataFrame, idx: int) -> dict:
    """Compute a feature vector for this trade setup — used for similarity matching."""
    if idx < 20 or idx >= len(df):
        return {}

    closes = pd.to_numeric(df["close"]).values
    volumes = pd.to_numeric(df["volume"]).values
    highs = pd.to_numeric(df["high"]).values
    lows = pd.to_numeric(df["low"]).values

    window = closes[:idx + 1]

    fp = {}

    # Price action features
    if len(window) >= 20:
        fp["rsi_14"] = _compute_rsi(window, 14)
        fp["vol_ratio_20"] = float(volumes[idx] / np.mean(volumes[max(0, idx - 20):idx])) if np.mean(volumes[max(0, idx - 20):idx]) > 0 else 1.0

        ema9 = _ema(window, 9)
        ema21 = _ema(window, 21)
        if ema9 and ema21 and ema21 != 0:
            fp["ema_spread_pct"] = round((ema9 - ema21) / ema21 * 100, 3)
            fp["price_vs_ema9_pct"] = round((closes[idx] - ema9) / ema9 * 100, 3)

        # Range compression (last 10 vs last 20)
        range_10 = np.max(highs[idx - 10:idx]) - np.min(lows[idx - 10:idx])
        range_20 = np.max(highs[idx - 20:idx]) - np.min(lows[idx - 20:idx])
        fp["range_compression"] = round(range_10 / range_20, 2) if range_20 > 0 else 1.0

        # Trend: price change over last 20 candles
        fp["trend_20_pct"] = round((closes[idx] - closes[idx - 20]) / closes[idx - 20] * 100, 3) if closes[idx - 20] > 0 else 0

        # Volume trend
        vol_recent = np.mean(volumes[idx - 5:idx])
        vol_older = np.mean(volumes[idx - 20:idx - 5])
        fp["vol_trend"] = round(vol_recent / vol_older, 2) if vol_older > 0 else 1.0

    return fp


def _generate_lesson(*, is_win, is_short, entry_price, optimal_entry,
                     exit_price, optimal_exit, entry_delay,
                     missed_signals, captured_pct, pnl, potential_pnl) -> str:
    """Generate a one-line actionable lesson from the postmortem."""
    direction = "SHORT" if is_short else "LONG"

    if is_win:
        if captured_pct > 80:
            return f"Buen trade {direction}. Capturamos {captured_pct:.0f}% del movimiento."
        elif captured_pct > 50:
            return f"Trade {direction} positivo pero dejamos {100-captured_pct:.0f}% en la mesa. Target podía ser ${optimal_exit:.2f}."
        else:
            left = potential_pnl - pnl
            return f"Ganamos ${pnl:.2f} pero el potencial era ${potential_pnl:.2f} (+${left:.2f}). Entry {entry_delay:.0f}min tarde."
    else:
        if entry_delay > 5:
            return f"Entramos {entry_delay:.0f}min tarde. Entry óptimo: ${optimal_entry:.2f} (habríamos ganado ${potential_pnl:.2f})."
        elif missed_signals:
            sig_names = ", ".join(s["type"] for s in missed_signals[:3])
            return f"Señales no detectadas en entry óptimo: {sig_names}. Potencial: ${potential_pnl:.2f}."
        elif potential_pnl <= 0:
            return f"No había trade viable en esta ventana. Mejor no haber entrado."
        else:
            return f"Entry cerca del óptimo pero perdimos. Potencial era ${potential_pnl:.2f} vs actual ${pnl:.2f}."


def _suggest_rule(*, is_win, signals_at_optimal, missed_signals,
                  fingerprint, entry_delay) -> dict | None:
    """Suggest a concrete IF/THEN rule based on the postmortem."""
    if not missed_signals and not signals_at_optimal:
        return None

    if is_win and signals_at_optimal:
        # Document what worked
        conditions = [f"{s['type']}={s.get('value', 'present')}" for s in signals_at_optimal[:3]]
        return {
            "type": "winning_pattern",
            "conditions": conditions,
            "action": "enter",
            "confidence": "needs_validation",
            "description": f"Trade ganador tenía: {', '.join(conditions)}",
        }

    if not is_win and missed_signals:
        # What we should have been looking for
        missed_names = [s["type"] for s in missed_signals[:3]]
        if entry_delay > 5:
            return {
                "type": "early_entry",
                "conditions": missed_names,
                "action": f"enter_when_{missed_names[0]}",
                "confidence": "needs_validation",
                "description": f"Entrada {entry_delay:.0f}min tarde. Detectar {', '.join(missed_names)} para entrar antes.",
            }
        elif any(s["type"] == "consolidation" for s in missed_signals):
            return {
                "type": "wait_for_consolidation",
                "conditions": ["consolidation_detected"],
                "action": "enter_at_breakout",
                "confidence": "needs_validation",
                "description": "Había consolidación previa. Esperar breakout de rango en vez de perseguir.",
            }

    return None


def _ema(data, period: int) -> float | None:
    """Compute EMA of the last `period` values."""
    if len(data) < period:
        return None
    arr = np.array(data[-period * 2:], dtype=float)
    multiplier = 2 / (period + 1)
    ema = arr[0]
    for val in arr[1:]:
        ema = (val - ema) * multiplier + ema
    return float(ema)


def _compute_rsi(data, period: int = 14) -> float:
    """Compute RSI from price array."""
    if len(data) < period + 1:
        return 50.0
    delta = np.diff(data[-(period + 1):])
    gain = np.mean(delta[delta > 0]) if any(delta > 0) else 0
    loss = -np.mean(delta[delta < 0]) if any(delta < 0) else 0
    if loss == 0:
        return 100.0
    rs = gain / loss
    return float(100 - (100 / (1 + rs)))


async def _fetch_binance_candles(symbol: str, tf: str,
                                  start: datetime, end: datetime) -> pd.DataFrame | None:
    """Fetch candles from Binance REST API for the postmortem window."""
    try:
        import aiohttp
        binance_sym = symbol.replace("/", "")
        start_ms = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000)
        url = (f"https://api.binance.com/api/v3/klines?"
               f"symbol={binance_sym}&interval={tf}"
               f"&startTime={start_ms}&endTime={end_ms}&limit=500")

        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()

        if not data:
            return None

        rows = []
        for k in data:
            rows.append({
                "ts": pd.Timestamp(k[0], unit="ms", tz="UTC"),
                "open": float(k[1]),
                "high": float(k[2]),
                "low": float(k[3]),
                "close": float(k[4]),
                "volume": float(k[5]),
            })
        return pd.DataFrame(rows)
    except Exception as e:
        log.debug("binance_candle_fetch_fail", error=str(e))
        return None

"""
Timing Predictor — predice CUÁNDO va a ocurrir un breakout, no solo QUE va a ocurrir.

Usa clustering de patrones históricos para estimar:
1. Minutos hasta el breakout (desde que se forma el setup)
2. Magnitud esperada del movimiento (% del precio)
3. Dirección más probable (long/short)
4. Correlación con BTC/ETH (si lideran el movimiento)

Se alimenta de los postmortems para aprender:
- "Cuando hay squeeze de N minutos con vol decreciente, el breakout
   ocurre en promedio M minutos después, con rango de X%"
"""
import numpy as np
import structlog
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass

log = structlog.get_logger()


@dataclass
class TimingPrediction:
    """Prediction of when and how big a breakout will be."""
    symbol: str
    setup_type: str              # "squeeze", "accumulation", "consolidation", "pre_breakout"
    estimated_minutes: float     # estimated minutes until breakout
    estimated_range_pct: float   # expected move size in %
    direction: str               # "long", "short", "unknown"
    confidence: float            # 0-100
    sample_size: int             # historical trades this is based on
    similar_outcomes: list       # brief summaries of similar past moves


async def predict_timing(db, symbol: str, candles_df, pool: str = "scalper") -> TimingPrediction | None:
    """
    Analyze current candles and predict when a breakout will occur.
    Uses historical postmortem data to estimate timing.
    """
    import pandas as pd

    if candles_df is None or len(candles_df) < 30:
        return None

    closes = pd.to_numeric(candles_df["close"]).values
    highs = pd.to_numeric(candles_df["high"]).values
    lows = pd.to_numeric(candles_df["low"]).values
    volumes = pd.to_numeric(candles_df["volume"]).values

    # ── Detect current setup type ──
    setup = _detect_setup(closes, highs, lows, volumes)
    if not setup:
        return None

    setup_type = setup["type"]
    setup_duration = setup["duration_candles"]
    setup_compression = setup.get("compression", 1.0)
    setup_vol_trend = setup.get("vol_trend", 1.0)

    # ── Load historical patterns ──
    try:
        postmortems = await db.select("trade_postmortems",
                                       filters={"pool": pool},
                                       order_by="-ts", limit=200)
    except Exception:
        postmortems = []

    if len(postmortems) < 3:
        # Not enough data — use known market patterns from literature
        return _literature_based_prediction(symbol, setup)

    # ── Match against historical fingerprints ──
    matches = []
    for pm in postmortems:
        fp = pm.get("pattern_fingerprint") or {}
        if not fp:
            continue

        # Check if this postmortem had a similar setup
        pm_compression = fp.get("range_compression", 1.0)
        pm_vol_trend = fp.get("vol_trend", 1.0)

        # Similarity: same type of compression + volume pattern
        compression_similar = abs(pm_compression - setup_compression) < 0.3
        vol_similar = abs(pm_vol_trend - setup_vol_trend) < 0.5

        if compression_similar and vol_similar:
            delay = pm.get("entry_delay_minutes", 0)
            potential = pm.get("potential_pnl", 0)
            optimal_entry = pm.get("optimal_entry", 0)
            optimal_exit = pm.get("optimal_exit", 0)
            is_win = pm.get("is_win", False)

            if optimal_entry > 0 and optimal_exit > 0:
                move_pct = abs(optimal_exit - optimal_entry) / optimal_entry * 100
            else:
                move_pct = 0

            matches.append({
                "symbol": pm.get("symbol", ""),
                "delay_minutes": delay,
                "move_pct": move_pct,
                "is_win": is_win,
                "potential_pnl": potential,
                "direction": "long" if (optimal_exit > optimal_entry) else "short",
            })

    if len(matches) < 2:
        return _literature_based_prediction(symbol, setup)

    # ── Compute predictions from matches ──
    avg_delay = np.mean([m["delay_minutes"] for m in matches])
    avg_move = np.mean([m["move_pct"] for m in matches])

    # Direction: majority vote
    long_count = sum(1 for m in matches if m["direction"] == "long")
    short_count = sum(1 for m in matches if m["direction"] == "short")
    direction = "long" if long_count > short_count else "short" if short_count > long_count else "unknown"

    # Win rate of historical similar setups
    win_rate = sum(1 for m in matches if m["is_win"]) / len(matches)

    # Confidence: based on sample size + consistency
    if len(matches) >= 8 and win_rate >= 0.5:
        confidence = 80
    elif len(matches) >= 5:
        confidence = 60
    elif len(matches) >= 3:
        confidence = 40
    else:
        confidence = 20

    # Adjust by setup quality
    if setup_compression < 0.5:  # Tight compression = higher conviction
        confidence = min(95, confidence + 10)
    if setup_vol_trend < 0.7:  # Decreasing volume in squeeze = classic setup
        confidence = min(95, confidence + 5)

    prediction = TimingPrediction(
        symbol=symbol,
        setup_type=setup_type,
        estimated_minutes=round(max(1, avg_delay - setup_duration), 1),
        estimated_range_pct=round(avg_move, 2),
        direction=direction,
        confidence=round(confidence, 1),
        sample_size=len(matches),
        similar_outcomes=[
            f"{m['symbol']}: {m['direction']} {m['move_pct']:.1f}% en {m['delay_minutes']:.0f}min {'✓' if m['is_win'] else '✗'}"
            for m in sorted(matches, key=lambda x: x["move_pct"], reverse=True)[:5]
        ],
    )

    # Save prediction
    try:
        await db.insert("timing_predictions", {
            "symbol": symbol,
            "pool": pool,
            "setup_type": setup_type,
            "estimated_minutes": prediction.estimated_minutes,
            "estimated_range_pct": prediction.estimated_range_pct,
            "direction": direction,
            "confidence": confidence,
            "sample_size": len(matches),
            "ts": datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        pass  # Table might not exist yet

    log.info("timing_prediction",
             symbol=symbol, setup=setup_type,
             est_min=prediction.estimated_minutes,
             est_range=prediction.estimated_range_pct,
             direction=direction, confidence=confidence,
             samples=len(matches))

    return prediction


def _detect_setup(closes, highs, lows, volumes) -> dict | None:
    """Detect what kind of pre-breakout setup is forming."""
    n = len(closes)
    if n < 20:
        return None

    # Range compression: compare last 10 candles range to last 20
    range_10 = np.max(highs[-10:]) - np.min(lows[-10:])
    range_20 = np.max(highs[-20:]) - np.min(lows[-20:])
    compression = range_10 / range_20 if range_20 > 0 else 1.0

    # Volume trend: recent vs older
    vol_recent = np.mean(volumes[-5:]) if n >= 5 else volumes[-1]
    vol_older = np.mean(volumes[-20:-5]) if n >= 20 else volumes[0]
    vol_trend = vol_recent / vol_older if vol_older > 0 else 1.0

    # Average candle body size (normalized)
    bodies = np.abs(closes[-10:] - np.array([highs[-10:][0]] * 10))  # simplified
    avg_body = np.mean(np.abs(closes[-10:] - closes[-11:-1])) if n >= 11 else 0
    avg_range = np.mean(highs[-10:] - lows[-10:])

    # Classify setup
    if compression < 0.5 and vol_trend < 0.8:
        # Tight range + decreasing volume = classic squeeze
        return {
            "type": "squeeze",
            "compression": compression,
            "vol_trend": vol_trend,
            "duration_candles": _count_squeeze_candles(closes, highs, lows),
        }
    elif compression < 0.6:
        # Moderate compression = consolidation
        return {
            "type": "consolidation",
            "compression": compression,
            "vol_trend": vol_trend,
            "duration_candles": 10,
        }
    elif vol_trend > 1.5 and compression > 0.7:
        # Volume increasing + range expanding = pre-breakout momentum
        return {
            "type": "pre_breakout",
            "compression": compression,
            "vol_trend": vol_trend,
            "duration_candles": 5,
        }
    elif compression < 0.7 and vol_trend < 1.0:
        # Moderate compression + flat volume = accumulation
        return {
            "type": "accumulation",
            "compression": compression,
            "vol_trend": vol_trend,
            "duration_candles": 15,
        }

    return None


def _count_squeeze_candles(closes, highs, lows) -> int:
    """Count how many candles the squeeze has lasted."""
    n = len(closes)
    if n < 5:
        return 0

    # Look backwards from current candle until range expands
    current_range = highs[-1] - lows[-1]
    count = 1
    for i in range(2, min(n, 50)):
        candle_range = highs[-i] - lows[-i]
        if candle_range > current_range * 2:
            break
        count += 1
    return count


def _literature_based_prediction(symbol: str, setup: dict) -> TimingPrediction:
    """
    Fallback prediction based on known market patterns from literature.
    Used when we don't have enough historical postmortem data.
    """
    setup_type = setup["type"]
    compression = setup.get("compression", 1.0)

    # Known patterns from quantitative research:
    if setup_type == "squeeze":
        # Squeezes typically break within 5-15 minutes on 1m charts
        # Tighter squeeze = sooner breakout
        est_min = max(3, 15 * compression)  # compression 0.3 → 4.5min, 0.5 → 7.5min
        est_range = max(0.3, 1.5 * (1 - compression))  # tighter squeeze = bigger move
    elif setup_type == "consolidation":
        est_min = 15
        est_range = 0.5
    elif setup_type == "pre_breakout":
        est_min = 5
        est_range = 0.8
    elif setup_type == "accumulation":
        est_min = 20
        est_range = 1.0
    else:
        est_min = 10
        est_range = 0.5

    return TimingPrediction(
        symbol=symbol,
        setup_type=setup_type,
        estimated_minutes=round(est_min, 1),
        estimated_range_pct=round(est_range, 2),
        direction="unknown",
        confidence=30,  # Low confidence without historical data
        sample_size=0,
        similar_outcomes=["Sin historial suficiente — predicción basada en literatura"],
    )


async def get_active_predictions(db, pool: str = "scalper") -> list[dict]:
    """Get timing predictions that haven't expired yet (< 30 min old)."""
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        rows = await db.select("timing_predictions",
                                order_by="-ts", limit=20)
        return [r for r in rows if r.get("ts", "") >= cutoff and r.get("pool") == pool]
    except Exception:
        return []

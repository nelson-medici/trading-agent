"""
Similarity Engine — encuentra trades históricos similares al setup actual.

Cuando el scalper detecta una oportunidad, busca los trades pasados con
fingerprint más parecido y calcula el win rate histórico de ese "perfil".

Si los 10 trades más similares tienen >70% win rate → boost al score.
Si tienen <30% → penalizar o evitar.

Funciona con los pattern_fingerprints generados por el PostmortemEngine.
"""
import numpy as np
import structlog
from datetime import datetime, timezone

log = structlog.get_logger()

# Feature keys used for similarity matching (from postmortem fingerprints)
FEATURE_KEYS = [
    "rsi_14",
    "vol_ratio_20",
    "ema_spread_pct",
    "price_vs_ema9_pct",
    "range_compression",
    "trend_20_pct",
    "vol_trend",
]

# Normalization ranges for each feature (approximate, for distance calc)
FEATURE_RANGES = {
    "rsi_14": 100.0,
    "vol_ratio_20": 5.0,
    "ema_spread_pct": 2.0,
    "price_vs_ema9_pct": 2.0,
    "range_compression": 2.0,
    "trend_20_pct": 10.0,
    "vol_trend": 5.0,
}


def compute_current_fingerprint(df) -> dict:
    """
    Compute the fingerprint for the current market state of a symbol.
    Same features as PostmortemEngine._compute_fingerprint but on live data.
    """
    if df is None or len(df) < 25:
        return {}

    import pandas as pd
    closes = pd.to_numeric(df["close"]).values
    volumes = pd.to_numeric(df["volume"]).values
    highs = pd.to_numeric(df["high"]).values if "high" in df.columns else closes
    lows = pd.to_numeric(df["low"]).values if "low" in df.columns else closes

    fp = {}
    idx = len(closes) - 1

    if len(closes) >= 20:
        # RSI
        fp["rsi_14"] = _compute_rsi(closes, 14)

        # Volume ratio
        avg_vol = np.mean(volumes[max(0, idx - 20):idx])
        fp["vol_ratio_20"] = float(volumes[idx] / avg_vol) if avg_vol > 0 else 1.0

        # EMA spread
        ema9 = _ema(closes, 9)
        ema21 = _ema(closes, 21)
        if ema9 and ema21 and ema21 != 0:
            fp["ema_spread_pct"] = round((ema9 - ema21) / ema21 * 100, 3)
            fp["price_vs_ema9_pct"] = round((closes[idx] - ema9) / ema9 * 100, 3)

        # Range compression
        range_10 = np.max(highs[idx - 10:idx]) - np.min(lows[idx - 10:idx])
        range_20 = np.max(highs[idx - 20:idx]) - np.min(lows[idx - 20:idx])
        fp["range_compression"] = round(range_10 / range_20, 2) if range_20 > 0 else 1.0

        # Trend
        fp["trend_20_pct"] = round((closes[idx] - closes[idx - 20]) / closes[idx - 20] * 100, 3) if closes[idx - 20] > 0 else 0

        # Volume trend
        vol_recent = np.mean(volumes[idx - 5:idx])
        vol_older = np.mean(volumes[idx - 20:idx - 5])
        fp["vol_trend"] = round(vol_recent / vol_older, 2) if vol_older > 0 else 1.0

    return fp


def compute_distance(fp1: dict, fp2: dict) -> float:
    """
    Compute normalized euclidean distance between two fingerprints.
    Lower = more similar. Range: 0 (identical) to ~sqrt(N) (completely different).
    """
    if not fp1 or not fp2:
        return float('inf')

    diffs_sq = []
    for key in FEATURE_KEYS:
        v1 = fp1.get(key)
        v2 = fp2.get(key)
        if v1 is None or v2 is None:
            continue
        range_val = FEATURE_RANGES.get(key, 1.0)
        normalized_diff = (float(v1) - float(v2)) / range_val
        diffs_sq.append(normalized_diff ** 2)

    if not diffs_sq:
        return float('inf')

    return float(np.sqrt(np.mean(diffs_sq)))


async def find_similar_trades(db, current_fp: dict, pool: str = "scalper",
                               top_n: int = 10) -> dict:
    """
    Find the most similar historical trades and compute win rate.

    Returns:
        {
            "similar_count": N,
            "win_rate": 0.0-1.0,
            "avg_pnl": float,
            "score_adjustment": int,  # +/- points to add to scalp score
            "confidence": "high" | "medium" | "low",
            "matches": [{"symbol", "is_win", "pnl", "distance", "lesson"}]
        }
    """
    if not current_fp:
        return {"similar_count": 0, "score_adjustment": 0, "confidence": "low"}

    try:
        postmortems = await db.select("trade_postmortems",
                                       filters={"pool": pool},
                                       order_by="-ts", limit=200)
    except Exception:
        return {"similar_count": 0, "score_adjustment": 0, "confidence": "low"}

    if len(postmortems) < 5:
        return {"similar_count": 0, "score_adjustment": 0, "confidence": "low"}

    # Compute distances
    scored = []
    for pm in postmortems:
        fp = pm.get("pattern_fingerprint") or {}
        if not fp:
            continue
        dist = compute_distance(current_fp, fp)
        if dist < float('inf'):
            scored.append({
                "symbol": pm.get("symbol", ""),
                "is_win": pm.get("is_win", False),
                "pnl": float(pm.get("actual_pnl", 0)),
                "potential_pnl": float(pm.get("potential_pnl", 0)),
                "distance": round(dist, 4),
                "lesson": pm.get("lesson", ""),
                "captured_pct": pm.get("captured_pct", 0),
            })

    # Sort by distance (most similar first)
    scored.sort(key=lambda x: x["distance"])
    top = scored[:top_n]

    if len(top) < 3:
        return {"similar_count": len(top), "score_adjustment": 0, "confidence": "low"}

    # Compute win rate of similar trades
    wins = sum(1 for t in top if t["is_win"])
    win_rate = wins / len(top)
    avg_pnl = sum(t["pnl"] for t in top) / len(top)
    avg_potential = sum(t["potential_pnl"] for t in top) / len(top)

    # Score adjustment based on historical win rate of similar setups
    if len(top) >= 8:
        confidence = "high"
        if win_rate >= 0.7:
            adjustment = 15  # Strong historical win rate → boost
        elif win_rate >= 0.5:
            adjustment = 5   # Decent
        elif win_rate >= 0.3:
            adjustment = -5  # Below average
        else:
            adjustment = -15  # Terrible historical performance → penalize
    elif len(top) >= 5:
        confidence = "medium"
        if win_rate >= 0.7:
            adjustment = 10
        elif win_rate >= 0.5:
            adjustment = 3
        elif win_rate >= 0.3:
            adjustment = -3
        else:
            adjustment = -10
    else:
        confidence = "low"
        adjustment = 0

    result = {
        "similar_count": len(top),
        "win_rate": round(win_rate, 2),
        "avg_pnl": round(avg_pnl, 4),
        "avg_potential_pnl": round(avg_potential, 4),
        "score_adjustment": adjustment,
        "confidence": confidence,
        "matches": top[:5],  # Return top 5 for transparency
    }

    log.info("similarity_check",
             pool=pool, similar=len(top), win_rate=round(win_rate, 2),
             adjustment=adjustment, confidence=confidence,
             avg_distance=round(sum(t["distance"] for t in top) / len(top), 4))

    return result


def _ema(data, period: int) -> float | None:
    if len(data) < period:
        return None
    arr = np.array(data[-period * 2:], dtype=float)
    multiplier = 2 / (period + 1)
    ema = arr[0]
    for val in arr[1:]:
        ema = (val - ema) * multiplier + ema
    return float(ema)


def _compute_rsi(data, period: int = 14) -> float:
    if len(data) < period + 1:
        return 50.0
    delta = np.diff(data[-(period + 1):])
    gain = np.mean(delta[delta > 0]) if any(delta > 0) else 0
    loss = -np.mean(delta[delta < 0]) if any(delta < 0) else 0
    if loss == 0:
        return 100.0
    return float(100 - (100 / (1 + gain / loss)))

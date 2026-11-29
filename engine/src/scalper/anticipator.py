"""
Señales anticipatorias para el scalper.

A diferencia de las señales de ENTRADA (que necesitan un micro-patrón en la vela actual),
estas señales detectan CONDICIONES EN FORMACIÓN — patrones que predicen un movimiento
inminente. Corren en paralelo y alimentan el score del detector.

Señales:
  1. Acumulación (squeeze): volumen sube + rango se comprime → breakout inminente
  2. EMA crossover: EMA9 cruza EMA21 → cambio de tendencia temprano
  3. Momentum divergence: precio lateral pero RSI/MACD divergen → movimiento próximo
  4. BTC correlation: BTC rompe → alts van a seguir
"""
import numpy as np
import pandas as pd
import structlog
from dataclasses import dataclass, field
from src.scalper.indicators import prepare, ema, atr, adx

log = structlog.get_logger()


@dataclass
class AnticipationSignal:
    """Una señal anticipatoria detectada."""
    name: str           # accumulation, ema_cross, divergence, btc_lead
    strength: float     # 0-100: qué tan fuerte es la señal
    direction: str      # "long", "short", "neutral"
    detail: str         # descripción humana
    urgency: float      # 0-1: qué tan pronto se espera el movimiento (1 = inminente)


def detect_accumulation(df: pd.DataFrame) -> AnticipationSignal | None:
    """
    Squeeze / Acumulación: el rango se comprime mientras el volumen sube.
    Esto predice un breakout inminente — el mercado está acumulando energía.

    Detecta: Bollinger Band width decreasing + volume increasing over last 20 candles.
    """
    d = prepare(df).iloc[:-1]
    if len(d) < 60:
        return None

    close = d["close"]
    volume = d["volume"]

    # Bollinger bandwidth (20-period)
    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    bb_width = (2 * std20 / sma20).dropna()
    if len(bb_width) < 20:
        return None

    # Compare current width vs recent average
    current_width = float(bb_width.iloc[-1])
    avg_width = float(bb_width.iloc[-20:].mean())
    width_ratio = current_width / avg_width if avg_width > 0 else 1

    # Volume trend: compare last 10 vs previous 10
    if len(volume) < 30:
        return None
    vol_recent = float(volume.iloc[-10:].mean())
    vol_prior = float(volume.iloc[-20:-10].mean())
    vol_ratio = vol_recent / vol_prior if vol_prior > 0 else 1

    # Squeeze = narrowing bands + rising volume
    is_squeeze = width_ratio < 0.8 and vol_ratio > 1.2

    if not is_squeeze:
        return None

    # Direction hint from EMA slope
    e9 = float(ema(close, 9).iloc[-1])
    e21 = float(ema(close, 21).iloc[-1])
    direction = "long" if e9 > e21 else "short" if e9 < e21 else "neutral"

    # Strength: tighter squeeze + more volume = stronger signal
    squeeze_strength = min(100, (1 - width_ratio) * 200)  # 0.8 ratio → 40, 0.5 → 100
    vol_strength = min(100, (vol_ratio - 1) * 100)  # 1.2 ratio → 20, 2.0 → 100
    strength = (squeeze_strength * 0.6 + vol_strength * 0.4)

    # Urgency: how compressed is the squeeze? Very tight = about to pop
    urgency = min(1.0, (1 - width_ratio) * 2.5)  # 0.6 ratio → 1.0 urgency

    return AnticipationSignal(
        name="accumulation",
        strength=round(strength, 1),
        direction=direction,
        detail=f"Squeeze BB {width_ratio:.2f}× · vol {vol_ratio:.1f}× · {direction}",
        urgency=round(urgency, 2),
    )


def detect_ema_crossover(df: pd.DataFrame) -> AnticipationSignal | None:
    """
    EMA9/EMA21 crossover: detecta cruces recientes (últimas 3 velas).
    Un golden cross (9 cruza arriba de 21) predice tendencia alcista temprana.
    Un death cross predice bajista.
    """
    d = prepare(df).iloc[:-1]
    if len(d) < 30:
        return None

    close = d["close"]
    e9 = ema(close, 9)
    e21 = ema(close, 21)

    # Check for crossover in last 3 candles
    for i in range(-3, 0):
        if i - 1 < -len(e9):
            continue
        prev_diff = float(e9.iloc[i - 1]) - float(e21.iloc[i - 1])
        curr_diff = float(e9.iloc[i]) - float(e21.iloc[i])

        if prev_diff <= 0 and curr_diff > 0:
            # Golden cross — bullish
            # Strength based on how much the EMAs separated after crossing
            separation = abs(curr_diff) / float(close.iloc[i]) * 10000  # basis points
            strength = min(100, separation * 10)  # 10 bps → 100
            candles_ago = abs(i)
            urgency = 1.0 - (candles_ago * 0.2)  # more recent = more urgent

            return AnticipationSignal(
                name="ema_cross",
                strength=round(max(strength, 30), 1),
                direction="long",
                detail=f"Golden cross EMA9/21 (hace {candles_ago} velas, sep {separation:.1f}bps)",
                urgency=round(max(urgency, 0.3), 2),
            )

        if prev_diff >= 0 and curr_diff < 0:
            # Death cross — bearish
            separation = abs(curr_diff) / float(close.iloc[i]) * 10000
            strength = min(100, separation * 10)
            candles_ago = abs(i)
            urgency = 1.0 - (candles_ago * 0.2)

            return AnticipationSignal(
                name="ema_cross",
                strength=round(max(strength, 30), 1),
                direction="short",
                detail=f"Death cross EMA9/21 (hace {candles_ago} velas, sep {separation:.1f}bps)",
                urgency=round(max(urgency, 0.3), 2),
            )

    return None


def detect_momentum_divergence(df: pd.DataFrame) -> AnticipationSignal | None:
    """
    Divergencia precio/RSI: precio hace nuevo mínimo pero RSI no (bullish divergence)
    o precio hace nuevo máximo pero RSI no (bearish divergence).
    Señal fuerte de reversión inminente.
    """
    d = prepare(df).iloc[:-1]
    if len(d) < 30:
        return None

    close = d["close"]
    # RSI
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / 7, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 7, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))

    if rsi.isna().iloc[-1]:
        return None

    # Look at last 15 candles for divergence
    window = 15
    recent_close = close.iloc[-window:]
    recent_rsi = rsi.iloc[-window:]

    # Find local minima/maxima in the window
    price_min_idx = recent_close.idxmin()
    price_max_idx = recent_close.idxmax()

    # Bullish divergence: price at or near low, RSI higher than at previous low
    current_price = float(close.iloc[-1])
    current_rsi = float(rsi.iloc[-1])
    window_low = float(recent_close.min())
    window_high = float(recent_close.max())

    # Is price near the low of the window? (within 0.3%)
    near_low = (current_price - window_low) / window_low < 0.003 if window_low > 0 else False
    rsi_at_low = float(rsi.loc[price_min_idx]) if not pd.isna(rsi.loc[price_min_idx]) else current_rsi

    if near_low and current_rsi > rsi_at_low + 5:
        # Price at low but RSI higher → bullish divergence
        div_strength = min(100, (current_rsi - rsi_at_low) * 5)
        return AnticipationSignal(
            name="divergence",
            strength=round(div_strength, 1),
            direction="long",
            detail=f"Divergencia alcista RSI: precio en mínimo pero RSI {current_rsi:.0f} > {rsi_at_low:.0f}",
            urgency=0.7,
        )

    # Bearish divergence
    near_high = (window_high - current_price) / window_high < 0.003 if window_high > 0 else False
    rsi_at_high = float(rsi.loc[price_max_idx]) if not pd.isna(rsi.loc[price_max_idx]) else current_rsi

    if near_high and current_rsi < rsi_at_high - 5:
        div_strength = min(100, (rsi_at_high - current_rsi) * 5)
        return AnticipationSignal(
            name="divergence",
            strength=round(div_strength, 1),
            direction="short",
            detail=f"Divergencia bajista RSI: precio en máximo pero RSI {current_rsi:.0f} < {rsi_at_high:.0f}",
            urgency=0.7,
        )

    return None


def detect_btc_lead(btc_df: pd.DataFrame, alt_df: pd.DataFrame) -> AnticipationSignal | None:
    """
    BTC como líder: si BTC acaba de romper (en las últimas 5 velas),
    los alts van a seguir. Entra en el alt ANTES de que se mueva.
    """
    btc = prepare(btc_df).iloc[:-1]
    alt = prepare(alt_df).iloc[:-1]
    if len(btc) < 30 or len(alt) < 30:
        return None

    btc_close = btc["close"]
    alt_close = alt["close"]

    # BTC movement in last 5 candles
    btc_ret5 = (float(btc_close.iloc[-1]) - float(btc_close.iloc[-6])) / float(btc_close.iloc[-6])
    alt_ret5 = (float(alt_close.iloc[-1]) - float(alt_close.iloc[-6])) / float(alt_close.iloc[-6])

    # BTC moved significantly (>0.3%) but alt hasn't followed yet (<0.1%)
    btc_moved = abs(btc_ret5) > 0.003
    alt_lagging = abs(alt_ret5) < abs(btc_ret5) * 0.3  # alt moved less than 30% of BTC's move

    if not (btc_moved and alt_lagging):
        return None

    direction = "long" if btc_ret5 > 0 else "short"
    gap_pct = abs(btc_ret5 - alt_ret5) * 100

    # Strength: bigger BTC move + bigger gap = stronger signal
    strength = min(100, gap_pct * 30)

    return AnticipationSignal(
        name="btc_lead",
        strength=round(strength, 1),
        direction=direction,
        detail=f"BTC {btc_ret5*100:+.2f}% vs alt {alt_ret5*100:+.2f}% — gap {gap_pct:.2f}%",
        urgency=0.9,  # BTC leads are time-sensitive
    )


def run_all_detectors(df: pd.DataFrame, btc_df: pd.DataFrame | None = None) -> list[AnticipationSignal]:
    """Run all anticipatory detectors on a symbol. Returns list of active signals."""
    signals = []

    sig = detect_accumulation(df)
    if sig:
        signals.append(sig)

    sig = detect_ema_crossover(df)
    if sig:
        signals.append(sig)

    sig = detect_momentum_divergence(df)
    if sig:
        signals.append(sig)

    if btc_df is not None:
        sig = detect_btc_lead(btc_df, df)
        if sig:
            signals.append(sig)

    return signals


def anticipation_score_boost(signals: list[AnticipationSignal]) -> tuple[float, str]:
    """
    Calculate a score boost from anticipatory signals.
    Returns (boost_points, reason).

    Multiple converging signals = higher boost.
    """
    if not signals:
        return 0.0, ""

    # Base: average strength of signals
    avg_strength = sum(s.strength for s in signals) / len(signals)

    # Convergence bonus: multiple signals in same direction multiply the effect
    directions = [s.direction for s in signals if s.direction != "neutral"]
    if len(directions) >= 2 and len(set(directions)) == 1:
        # All signals agree on direction
        convergence_mult = 1.0 + (len(directions) - 1) * 0.3  # 2 signals = 1.3×, 3 = 1.6×
    else:
        convergence_mult = 1.0

    # Urgency factor: more urgent signals get more weight
    max_urgency = max(s.urgency for s in signals)
    urgency_mult = 0.7 + max_urgency * 0.3  # 0.7-1.0

    boost = (avg_strength / 100) * 20 * convergence_mult * urgency_mult  # max ~30 points
    boost = round(min(boost, 30), 1)  # cap at 30

    names = [f"{s.name}({s.direction})" for s in signals]
    reason = f"+{boost:.0f}pts anticipación: {', '.join(names)}"

    return boost, reason

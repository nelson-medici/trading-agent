"""
Indicadores y reglas puras del scalper (sin I/O, testeables).

Todo opera sobre un DataFrame de velas de 1 minuto con columnas
ts/open/high/low/close/volume, ordenado ascendente. La ÚLTIMA fila se asume
en formación (vela abierta) y se descarta para las señales.
"""
from dataclasses import dataclass, field
import numpy as np
import pandas as pd


DEFAULTS = {
    # Entrada (modo momentum breakout)
    "breakout_lookback": 10,
    "volume_mult": 1.5,
    "max_spread_pct": 0.0005,
    "max_chase_pct": 0.0015,        # no perseguir si el ask ya se alejó del cierre de ruptura
    "max_extension_atr": 3.0,       # cierre no más de N×ATR por encima de la EMA9
    "max_body_atr": 4.0,            # vela de ruptura no "exhausta"
    # Entrada (modo RSI reversal)
    "rsi_period": 7,
    "rsi_oversold": 25,             # 25 instead of 20: catches more bounces
    "rsi_overbought": 80,
    "rsi_target_rr": 2.0,           # R:R del modo RSI (was 1.5, need better reward)
    # Selección de modo
    "scalper_mode": "auto",         # "momentum" | "rsi" | "auto" (auto elige por ADX)
    "adx_momentum_threshold": 25,   # ADX > esto → momentum; ADX < → RSI
    # Riesgo por trade
    "risk_atr_mult": 2.0,           # was 1.5 — wider stop = survive noise
    "min_risk_pct": 0.004,          # was 0.003 — min 0.4% stop distance
    "max_risk_pct": 0.010,          # was 0.006 — allow up to 1% for volatile assets
    "min_atr_pct": 0.0006,          # por debajo de esto el target no es alcanzable neto de comisión
    "target_rr": 2.0,
    "commission_per_side_pct": 0.001,
    # Venue (SIMULADO): "spot" (default) | "perp" (futuros USDⓈ-M simulados; ver execution/perp_sim.py)
    "venue": "spot",
    "leverage": 1,                  # solo perp; máximo 3
    "perp_slippage_per_side": 0.0002,
    # Gestión
    "breakeven_at_r": 1.5,          # was 1.0 — wait longer before moving stop to BE
    "trail_at_r": 2.0,              # was 1.5 — trail only after 2R profit
    "time_stop_min": 10,
    "time_stop_min_r": 0.25,
    "cooldown_after_loss_min": 3,
    "symbol_cooldown_after_loss_min": 10,  # global per-symbol cooldown after a loss
    "min_confirmations": 2,               # require N+ aligned signals before entry
    "no_entry_last_min": 3,
    # Cortes de sesión
    "max_consecutive_losses": 4,
    "max_session_loss_pct": 0.02,
    "profit_lock_trigger_pct": 0.015,
    "profit_lock_giveback": 0.5,
    "min_regime_score": 40,
    "regime_streak_to_stop": 3,
    "flash_crash_pct": 0.015,
    # Detector
    "alert_threshold": 75,
    "vol_alert_prob": 45,           # radar: % de probabilidad de movimiento grande (4h) que dispara alerta / auto-inicio
    "vol_alert_exceptional": 65,    # radar: a partir de acá además genera una alerta en el portal
    "alert_cooldown_min": 60,
    # Ventanas horarias activas (UTC)
    "active_windows_utc": [
        [13, 17],   # Apertura NYSE (13:00-17:00 UTC)
        [0, 2],     # Sesión asiática (00:00-02:00 UTC)
        [7, 9],     # Apertura europea (07:00-09:00 UTC)
    ],
    "enforce_windows": True,  # si False, opera a cualquier hora
    # Shorts
    "allow_short": True,            # habilitar SHORT en mercados bajistas
    "short_rsi_overbought": 75,     # RSI overbought para short reversal
    "short_target_rr": 2.0,        # R:R para shorts
    # Capital por sesión (el split a Savings es política global en portfolio/savings.py)
    "capital_mode": "fixed",        # "fixed" (monto fijo) | "percent" (% del pool)
    "capital_pct": 0.8,            # si mode=percent: usar 80% del cash del pool
    "capital_max_usd": 500,        # tope máximo por sesión en modo percent
    "capital_min_usd": 10,         # piso mínimo por sesión
}


def merged_params(cfg: dict | None) -> dict:
    out = dict(DEFAULTS)
    for k, v in (cfg or {}).items():
        if v is not None:
            out[k] = v
    return out


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c])
    return df.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df: pd.DataFrame, n: int = 14) -> tuple[float, float, float]:
    """Devuelve (adx, +DI, -DI) del último valor."""
    if len(df) < n * 2:
        return 0.0, 0.0, 0.0
    up = df["high"].diff()
    dn = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    atr_ = tr.ewm(alpha=1 / n, adjust=False).mean().replace(0, np.nan)
    pdi = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_
    mdi = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    adx_ = dx.ewm(alpha=1 / n, adjust=False).mean()
    f = lambda x: float(x) if pd.notna(x) else 0.0
    return f(adx_.iloc[-1]), f(pdi.iloc[-1]), f(mdi.iloc[-1])


def resample_5m(df: pd.DataFrame) -> pd.DataFrame:
    g = df.set_index("ts").resample("5min")
    out = pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
        "close": g["close"].last(), "volume": g["volume"].sum(),
    }).dropna().reset_index()
    return out


def _clip01(x: float) -> float:
    return float(max(0.0, min(1.0, x)))


# ------------------------------------------------------------------
# SCALP SCORE: ¿este mercado está "scalpeable" ahora?
# ------------------------------------------------------------------

def scalp_score(df: pd.DataFrame, params: dict | None = None) -> tuple[float, dict, str, str]:
    """
    Score 0-100 de aptitud para scalping BIDIRECCIONAL en 1m.
    Componentes: volatilidad (25) · volumen relativo (25) · rango (20) ·
    tendencia direccional (20) · ausencia de crash extremo (10).

    Retorna: (score, components, note, bias_direction)
    bias_direction: "long" | "short" | "neutral"
    """
    p = merged_params(params)
    d = prepare(df).iloc[:-1]  # solo velas cerradas
    if len(d) < 90:
        return 0.0, {}, "datos insuficientes", "neutral"

    close = d["close"]
    last = float(close.iloc[-1])
    atr_pct = (atr(d) / close).iloc[-360:]
    atr_last = float(atr_pct.iloc[-1])
    vol_rank = float((atr_pct <= atr_last).mean())  # percentil del ATR actual

    v = d["volume"]
    recent = float(v.iloc[-60:].sum())
    prior = v.iloc[:-60]
    prior_per_hour = float(prior.sum()) / (len(prior) / 60) if len(prior) >= 30 else 0.0
    vol_ratio = recent / prior_per_hour if prior_per_hour > 0 else 1.0

    rng5 = float((d["high"].iloc[-5:].max() - d["low"].iloc[-5:].min()) / last)

    adx_v, pdi, mdi = adx(resample_5m(d))
    ema50_val = float(ema(close, 50).iloc[-1])
    up_bias = pdi > mdi and last > ema50_val
    down_bias = mdi > pdi and last < ema50_val
    has_direction = up_bias or down_bias

    # Determine bias direction
    if up_bias:
        bias_direction = "long"
    elif down_bias:
        bias_direction = "short"
    else:
        bias_direction = "neutral"

    ret15 = float(last / close.iloc[-16] - 1) if len(close) > 16 else 0.0
    allow_short = p.get("allow_short", False)
    # Crash is only dangerous if we can't short — otherwise it's an opportunity
    crashed = ret15 <= -2 * p["flash_crash_pct"] and not allow_short

    # Trend component: full weight for ANY direction, reduced only when neutral
    trend_raw = _clip01((adx_v - 15) / 20) * 100
    if has_direction:
        trend_score = trend_raw  # full weight — market is trending (either direction)
    else:
        trend_score = trend_raw * 0.3  # neutral/choppy — penalize

    comp = {
        "volatility": round(vol_rank * 100, 1),
        "volume": round(_clip01((vol_ratio - 0.8) / 1.2) * 100, 1),
        "range": round(_clip01(rng5 / 0.006) * 100, 1),
        "trend": round(trend_score, 1),
        "no_crash": 0.0 if crashed else 100.0,
        "atr_pct": round(atr_last * 100, 4),
        "vol_ratio": round(vol_ratio, 2),
        "range5_pct": round(rng5 * 100, 3),
        "adx": round(adx_v, 1),
        "up_bias": bool(up_bias),
        "down_bias": bool(down_bias),
        "bias_direction": bias_direction,
        "ret15_pct": round(ret15 * 100, 2),
    }
    score = (0.25 * comp["volatility"] + 0.25 * comp["volume"] + 0.20 * comp["range"]
             + 0.20 * comp["trend"] + 0.10 * comp["no_crash"])

    note = ""
    if crashed:
        score = min(score, 25.0)
        note = f"caída de {ret15 * 100:.1f}% en 15 min (shorts deshabilitados)"
    elif atr_last < p["min_atr_pct"]:
        score = min(score, 30.0)
        note = "volatilidad insuficiente para cubrir comisiones"
    elif not has_direction:
        score = min(score, 65.0)
        note = "sin dirección clara (mercado lateral)"
    elif down_bias and not allow_short:
        score = min(score, 65.0)
        note = "tendencia bajista pero shorts deshabilitados"
    # If has_direction AND can trade it → no cap, full score
    return round(float(score), 1), comp, note, bias_direction


def flash_crash(df: pd.DataFrame, pct: float, minutes: int = 5) -> float | None:
    """Retorno de los últimos `minutes` si es peor que -pct; si no, None."""
    d = prepare(df)
    if len(d) <= minutes:
        return None
    ret = float(d["close"].iloc[-1] / d["close"].iloc[-1 - minutes] - 1)
    return ret if ret <= -pct else None


# ------------------------------------------------------------------
# SEÑAL DE ENTRADA: ruptura con volumen + filtros
# ------------------------------------------------------------------

@dataclass
class EntrySignal:
    ok: bool
    reason: str
    candle_ts: str = ""
    entry: float = 0.0
    stop: float = 0.0
    target: float = 0.0
    risk_pct: float = 0.0
    detail: dict = field(default_factory=dict)


def entry_signal(df: pd.DataFrame, bid: float, ask: float, params: dict | None = None) -> EntrySignal:
    p = merged_params(params)
    d = prepare(df).iloc[:-1]  # la última vela está en formación
    n = int(p["breakout_lookback"])
    if len(d) < max(n + 2, 60):
        return EntrySignal(False, "datos insuficientes")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    sig = d.iloc[-1]
    prev = d.iloc[-1 - n:-1]
    close = float(sig["close"])
    ts = sig["ts"].isoformat()

    a = float(atr(d).iloc[-1])
    atr_pct = a / close if close > 0 else 0.0
    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo: el target no cubre comisiones", ts)

    level = float(prev["high"].max())
    if close <= level:
        return EntrySignal(False, f"sin ruptura: cierre {close:.6g} ≤ máx {n} velas {level:.6g}", ts)

    avg_vol = float(d["volume"].iloc[-21:-1].mean())
    vol = float(sig["volume"])
    if avg_vol <= 0 or vol < p["volume_mult"] * avg_vol:
        ratio = vol / avg_vol if avg_vol > 0 else 0
        return EntrySignal(False, f"ruptura sin volumen ({ratio:.1f}× < {p['volume_mult']}×)", ts)

    e9 = float(ema(d["close"], 9).iloc[-1])
    e21 = float(ema(d["close"], 21).iloc[-1])
    if not (e9 > e21):
        return EntrySignal(False, "EMA9 ≤ EMA21: micro-tendencia no acompaña", ts)

    w = d.iloc[-120:]
    tp = (w["high"] + w["low"] + w["close"]) / 3
    vwap = float((tp * w["volume"]).sum() / w["volume"].sum()) if float(w["volume"].sum()) > 0 else close
    if close < vwap:
        return EntrySignal(False, "precio por debajo del VWAP de 2h", ts)

    if close - e9 > p["max_extension_atr"] * a:
        return EntrySignal(False, "sobre-extendido respecto de EMA9 (riesgo de reversión)", ts)
    if abs(close - float(sig["open"])) > p["max_body_atr"] * a:
        return EntrySignal(False, f"vela de ruptura exhausta (cuerpo > {p['max_body_atr']}×ATR)", ts)

    mid = (bid + ask) / 2
    spread = (ask - bid) / mid
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)
    if ask > close * (1 + p["max_chase_pct"]):
        return EntrySignal(False, "el precio ya se escapó de la ruptura (no perseguir)", ts)
    if ask < level:
        return EntrySignal(False, "ruptura fallida: precio volvió debajo del nivel", ts)

    risk_pct = float(min(max(p["risk_atr_mult"] * atr_pct, p["min_risk_pct"]), p["max_risk_pct"]))
    entry = ask
    stop = entry * (1 - risk_pct)
    target = entry * (1 + risk_pct * p["target_rr"])
    return EntrySignal(True, f"ruptura de {n} velas con volumen {vol / avg_vol:.1f}×", ts, entry, stop, target, risk_pct, {
        "level": level, "atr_pct": atr_pct, "vol_ratio": vol / avg_vol, "vwap": vwap, "spread": spread,
        "mode": "momentum", "side": "LONG",
    })


def trend_pullback_signal(df: pd.DataFrame, bid: float, ask: float,
                          params: dict | None = None, direction: str = "long") -> EntrySignal:
    """
    Trend Pullback: precio en tendencia fuerte, retrocede al EMA9 y rebota.
    Captura continuaciones después de un breakout inicial.

    LONG: EMA9 > EMA21, ambas subiendo, precio retrocede a EMA9, vela alcista
    SHORT: EMA9 < EMA21, ambas bajando, precio sube a EMA9, vela bajista
    """
    p = merged_params(params)
    d = prepare(df).iloc[:-1]
    if len(d) < 60:
        return EntrySignal(False, "datos insuficientes para trend pullback")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    close = d["close"]
    last_close = float(close.iloc[-1])
    ts = d["ts"].iloc[-1].isoformat()

    a = float(atr(d).iloc[-1])
    atr_pct = a / last_close if last_close > 0 else 0
    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo para pullback", ts)

    e9 = ema(close, 9)
    e21 = ema(close, 21)
    e9_now = float(e9.iloc[-1])
    e21_now = float(e21.iloc[-1])
    e9_prev = float(e9.iloc[-3])
    e21_prev = float(e21.iloc[-3])

    # Spread check
    mid_price = (bid + ask) / 2
    spread = (ask - bid) / mid_price if mid_price > 0 else 0
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    # Recent price action: check if there was a strong move in last 15 candles
    recent = d.iloc[-15:]
    move_pct = (float(recent["high"].max()) - float(recent["low"].min())) / float(recent["low"].min())

    if direction == "long":
        # Trend must be UP: EMA9 > EMA21, both rising
        if not (e9_now > e21_now):
            return EntrySignal(False, "EMA9 ≤ EMA21: sin tendencia alcista", ts)
        if not (e9_now > e9_prev):
            return EntrySignal(False, "EMA9 no sube: momentum débil", ts)
        if move_pct < 0.010:  # need at least 1.0% move in 15 candles
            return EntrySignal(False, f"movimiento reciente {move_pct*100:.2f}% < 1.0%: sin impulso", ts)

        # Price must have pulled back NEAR EMA9 (within 0.3% above it)
        dist_to_ema9 = (last_close - e9_now) / e9_now
        if dist_to_ema9 > 0.003:
            return EntrySignal(False, f"precio {dist_to_ema9*100:.2f}% arriba de EMA9: esperar pullback", ts)
        if last_close < e9_now * 0.997:
            return EntrySignal(False, "precio demasiado debajo de EMA9: pullback muy profundo", ts)

        # Current candle must be bullish (bounce from EMA9)
        is_bounce = last_close > float(d["open"].iloc[-1])
        if not is_bounce:
            return EntrySignal(False, "vela no es alcista: sin rebote del EMA9", ts)

        # Previous candle touched or approached EMA9 from above
        prev_low = float(d["low"].iloc[-2])
        if prev_low > e9_now * 1.003:
            return EntrySignal(False, "vela previa no tocó EMA9: sin pullback", ts)

        entry = ask
        stop = min(e9_now, float(d["low"].iloc[-3:].min())) - a * 0.5
        risk_pct = (entry - stop) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target = entry + (entry - stop) * float(p["target_rr"])

        return EntrySignal(True, f"trend pullback EMA9 (move {move_pct*100:.1f}%, dist {dist_to_ema9*100:.2f}%)", ts,
                           entry, stop, target, risk_pct, {
                               "ema9": e9_now, "ema21": e21_now, "move_pct": move_pct,
                               "dist_ema9": dist_to_ema9, "mode": "trend_pullback", "side": "LONG",
                           })

    else:  # SHORT pullback
        if not p.get("allow_short", False):
            return EntrySignal(False, "shorts deshabilitados")
        if not (e9_now < e21_now):
            return EntrySignal(False, "EMA9 ≥ EMA21: sin tendencia bajista", ts)
        if not (e9_now < e9_prev):
            return EntrySignal(False, "EMA9 no baja: momentum débil", ts)
        if move_pct < 0.010:
            return EntrySignal(False, f"movimiento reciente {move_pct*100:.2f}% < 1.0%: sin impulso", ts)

        dist_to_ema9 = (e9_now - last_close) / e9_now
        if dist_to_ema9 > 0.003:
            return EntrySignal(False, f"precio {dist_to_ema9*100:.2f}% debajo de EMA9: esperar pullback", ts)
        if last_close > e9_now * 1.003:
            return EntrySignal(False, "precio demasiado arriba de EMA9: pullback muy profundo", ts)

        is_rejection = last_close < float(d["open"].iloc[-1])
        if not is_rejection:
            return EntrySignal(False, "vela no es bajista: sin rechazo del EMA9", ts)

        prev_high = float(d["high"].iloc[-2])
        if prev_high < e9_now * 0.997:
            return EntrySignal(False, "vela previa no tocó EMA9: sin pullback", ts)

        entry = bid
        stop = max(e9_now, float(d["high"].iloc[-3:].max())) + a * 0.5
        risk_pct = (stop - entry) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target = entry - (stop - entry) * float(p["target_rr"])

        return EntrySignal(True, f"SHORT trend pullback EMA9 (move {move_pct*100:.1f}%)", ts,
                           entry, stop, target, risk_pct, {
                               "ema9": e9_now, "ema21": e21_now, "move_pct": move_pct,
                               "dist_ema9": dist_to_ema9, "mode": "trend_pullback_short", "side": "SHORT",
                           })


def orb_entry_signal(df: pd.DataFrame, bid: float, ask: float,
                     params: dict | None = None, direction: str = "long") -> EntrySignal:
    """
    Opening Range Breakout entry: precio rompe un rango de consolidación estrecho.
    El stop va DEBAJO del rango de consolidación (no pegado al precio actual).
    Patrón: 10+ velas en rango estrecho → vela de ruptura con volumen.
    """
    p = merged_params(params)
    d = prepare(df).iloc[:-1]
    if len(d) < 35:
        return EntrySignal(False, "datos insuficientes para ORB")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    close = d["close"]
    volume = d["volume"]
    ts = d["ts"].iloc[-1].isoformat()

    a = float(atr(d).iloc[-1])
    atr_pct = a / float(close.iloc[-1]) if float(close.iloc[-1]) > 0 else 0
    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo para ORB", ts)

    # Find consolidation range (look back 15 candles, exclude last)
    consol = d.iloc[-16:-1]
    prior = d.iloc[-31:-16]

    consol_high = float(consol["high"].max())
    consol_low = float(consol["low"].min())
    consol_range = consol_high - consol_low
    prior_range = float(prior["high"].max() - prior["low"].min())

    if prior_range <= 0 or consol_range <= 0:
        return EntrySignal(False, "sin rango válido", ts)

    range_ratio = consol_range / prior_range
    if range_ratio > 0.6:
        return EntrySignal(False, f"rango no comprimido ({range_ratio:.2f}×)", ts)

    last = d.iloc[-1]
    last_close = float(last["close"])
    last_open = float(last["open"])

    # Volume: breakout candle must have above-average volume
    avg_vol = float(volume.iloc[-21:-1].mean())
    breakout_vol = float(last["volume"])
    vol_ratio = breakout_vol / avg_vol if avg_vol > 0 else 0

    # Spread check
    mid = (bid + ask) / 2
    spread = (ask - bid) / mid if mid > 0 else 0
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    if direction == "long":
        if not (last_close > consol_high and last_close > last_open):
            return EntrySignal(False, f"sin ruptura alcista del rango ({consol_high:.6g})", ts)
        if vol_ratio < 1.3:
            return EntrySignal(False, f"ruptura sin volumen ({vol_ratio:.1f}×)", ts)

        entry = ask
        # Stop below the consolidation range — wider, safer stop
        stop = consol_low - a * 0.3
        risk_pct = (entry - stop) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target = entry + (entry - stop) * float(p["target_rr"])

        return EntrySignal(True,
            f"ORB breakout ↑ (rango {range_ratio:.2f}×, vol {vol_ratio:.1f}×)", ts,
            entry, stop, target, risk_pct, {
                "consol_high": consol_high, "consol_low": consol_low,
                "range_ratio": range_ratio, "vol_ratio": vol_ratio,
                "mode": "orb_breakout", "side": "LONG",
            })

    else:  # SHORT
        if not p.get("allow_short", False):
            return EntrySignal(False, "shorts deshabilitados")
        if not (last_close < consol_low and last_close < last_open):
            return EntrySignal(False, f"sin ruptura bajista del rango ({consol_low:.6g})", ts)
        if vol_ratio < 1.3:
            return EntrySignal(False, f"ruptura sin volumen ({vol_ratio:.1f}×)", ts)

        entry = bid
        stop = consol_high + a * 0.3
        risk_pct = (stop - entry) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target = entry - (stop - entry) * float(p["target_rr"])

        return EntrySignal(True,
            f"ORB breakout ↓ (rango {range_ratio:.2f}×, vol {vol_ratio:.1f}×)", ts,
            entry, stop, target, risk_pct, {
                "consol_high": consol_high, "consol_low": consol_low,
                "range_ratio": range_ratio, "vol_ratio": vol_ratio,
                "mode": "orb_breakout_short", "side": "SHORT",
            })


def short_breakdown_signal(df: pd.DataFrame, bid: float, ask: float, params: dict | None = None) -> EntrySignal:
    """
    Señal de SHORT: breakdown debajo del mínimo de N velas con volumen.
    Mirror exacto de entry_signal pero para ventas en corto.
    """
    p = merged_params(params)
    if not p.get("allow_short", False):
        return EntrySignal(False, "shorts deshabilitados")

    d = prepare(df).iloc[:-1]
    n = int(p["breakout_lookback"])
    if len(d) < max(n + 2, 60):
        return EntrySignal(False, "datos insuficientes")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    sig = d.iloc[-1]
    prev = d.iloc[-1 - n:-1]
    close = float(sig["close"])
    ts = sig["ts"].isoformat()

    a = float(atr(d).iloc[-1])
    atr_pct = a / close if close > 0 else 0.0
    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo", ts)

    # Breakdown: close below the minimum of last N candles
    level = float(prev["low"].min())
    if close >= level:
        return EntrySignal(False, f"sin breakdown: cierre {close:.6g} ≥ mín {n} velas {level:.6g}", ts)

    avg_vol = float(d["volume"].iloc[-21:-1].mean())
    vol = float(sig["volume"])
    if avg_vol <= 0 or vol < p["volume_mult"] * avg_vol:
        ratio = vol / avg_vol if avg_vol > 0 else 0
        return EntrySignal(False, f"breakdown sin volumen ({ratio:.1f}× < {p['volume_mult']}×)", ts)

    e9 = float(ema(d["close"], 9).iloc[-1])
    e21 = float(ema(d["close"], 21).iloc[-1])
    if not (e9 < e21):
        return EntrySignal(False, "EMA9 ≥ EMA21: micro-tendencia no acompaña el short", ts)

    w = d.iloc[-120:]
    tp = (w["high"] + w["low"] + w["close"]) / 3
    vwap = float((tp * w["volume"]).sum() / w["volume"].sum()) if float(w["volume"].sum()) > 0 else close
    if close > vwap:
        return EntrySignal(False, "precio por encima del VWAP: no shortear contra flujo", ts)

    mid = (bid + ask) / 2
    spread = (ask - bid) / mid
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    risk_pct = float(min(max(p["risk_atr_mult"] * atr_pct, p["min_risk_pct"]), p["max_risk_pct"]))
    entry = bid  # short sells at bid
    stop = entry * (1 + risk_pct)  # stop ABOVE entry
    target = entry * (1 - risk_pct * p.get("short_target_rr", p["target_rr"]))  # target BELOW
    return EntrySignal(True, f"SHORT breakdown de {n} velas con volumen {vol / avg_vol:.1f}×", ts, entry, stop, target, risk_pct, {
        "level": level, "atr_pct": atr_pct, "vol_ratio": vol / avg_vol, "vwap": vwap, "spread": spread,
        "mode": "momentum_short", "side": "SHORT",
    })


def short_rsi_signal(df: pd.DataFrame, bid: float, ask: float, params: dict | None = None) -> EntrySignal:
    """
    Señal de SHORT por RSI overbought: RSI cruza debajo de 75 tras estar arriba.
    """
    p = merged_params(params)
    if not p.get("allow_short", False):
        return EntrySignal(False, "shorts deshabilitados")

    d = prepare(df).iloc[:-1]
    period = int(p["rsi_period"])
    if len(d) < max(period + 5, 60):
        return EntrySignal(False, "datos insuficientes para RSI short")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    close = d["close"]
    rsi = _rsi(close, period)
    rsi_now = float(rsi.iloc[-1])
    rsi_prev = float(rsi.iloc[-2])
    rsi_prev2 = float(rsi.iloc[-3]) if len(rsi) > 2 else rsi_prev
    ts = d["ts"].iloc[-1].isoformat()

    a = float(atr(d).iloc[-1])
    last_close = float(close.iloc[-1])
    atr_pct = a / last_close if last_close > 0 else 0

    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo para RSI short", ts)

    overbought = float(p.get("short_rsi_overbought", 75))
    crossed_down = (rsi_prev >= overbought or rsi_prev2 >= overbought) and rsi_now < overbought

    if not crossed_down:
        return EntrySignal(False, f"RSI({period}) = {rsi_now:.1f}, sin cruce de sobrecompra", ts)

    # Trend filter: EMA20 — only short if price is approaching or below
    e20 = float(ema(close, 20).iloc[-1])
    if last_close > e20 + a * 1.5:
        return EntrySignal(False, "RSI cruzó pero precio muy arriba de EMA20 (tendencia fuerte)", ts)

    mid = (bid + ask) / 2
    spread = (ask - bid) / mid
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    # Stop: above the recent high (last 5 candles)
    recent_high = float(d["high"].iloc[-5:].max())
    risk_pct = float(min(max((recent_high - bid) / bid, p["min_risk_pct"]), p["max_risk_pct"]))

    entry = bid
    stop = recent_high
    rr = float(p.get("short_target_rr", 2.0))
    target = entry - (stop - entry) * rr

    return EntrySignal(True, f"SHORT RSI({period}) cruce sobrecompra {rsi_prev:.0f}→{rsi_now:.0f}", ts,
                       entry, stop, target, risk_pct, {
                           "rsi_now": rsi_now, "rsi_prev": rsi_prev, "ema20": e20,
                           "recent_high": recent_high, "spread": spread,
                           "mode": "rsi_short", "side": "SHORT",
                       })


# ------------------------------------------------------------------
# SEÑAL DE ENTRADA: VWAP Bounce
# ------------------------------------------------------------------

def vwap_bounce_signal(df: pd.DataFrame, bid: float, ask: float,
                       params: dict | None = None, direction: str = "long") -> EntrySignal:
    """
    VWAP Bounce: precio toca el VWAP y rebota con volumen.
    El VWAP actúa como imán/soporte/resistencia dinámico.

    LONG: precio cae al VWAP, rebota con volumen → compra
    SHORT: precio sube al VWAP, rechaza con volumen → venta
    """
    p = merged_params(params)
    d = prepare(df).iloc[:-1]
    if len(d) < 120:  # necesitamos 2h de datos para VWAP
        return EntrySignal(False, "datos insuficientes para VWAP")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    close = d["close"]
    high = d["high"]
    low = d["low"]
    volume = d["volume"]
    last_close = float(close.iloc[-1])
    ts = d["ts"].iloc[-1].isoformat()

    a = float(atr(d).iloc[-1])
    atr_pct = a / last_close if last_close > 0 else 0
    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo para VWAP bounce", ts)

    # Calcular VWAP de las últimas 2 horas (120 velas de 1m)
    w = d.iloc[-120:]
    typical = (w["high"] + w["low"] + w["close"]) / 3
    cum_tp_vol = (typical * w["volume"]).cumsum()
    cum_vol = w["volume"].cumsum()
    vwap_series = cum_tp_vol / cum_vol.replace(0, np.nan)
    vwap = float(vwap_series.iloc[-1]) if pd.notna(vwap_series.iloc[-1]) else last_close

    # Distance to VWAP
    dist_to_vwap = (last_close - vwap) / vwap if vwap > 0 else 0

    # Volume confirmation
    avg_vol = float(volume.iloc[-21:-1].mean())
    last_vol = float(volume.iloc[-1])
    vol_ratio = last_vol / avg_vol if avg_vol > 0 else 1

    # Spread check
    mid = (bid + ask) / 2
    spread = (ask - bid) / mid if mid > 0 else 0
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    # Relaxed thresholds when high_confidence (score ≥85)
    vwap_vol_min = p.get("_vwap_vol_ratio", 1.2)
    vwap_dist_max = p.get("_vwap_dist_pct", 0.001)

    if direction == "long":
        # LONG bounce: precio debe estar CERCA del VWAP (entre -0.5% y +0.1%)
        # Si está muy debajo del VWAP, es señal bajista, NO un bounce
        if dist_to_vwap > vwap_dist_max:
            return EntrySignal(False, f"precio {dist_to_vwap*100:.2f}% arriba del VWAP — sin rebote", ts)
        if dist_to_vwap < -0.005:
            return EntrySignal(False, f"precio {abs(dist_to_vwap)*100:.2f}% DEBAJO del VWAP — mercado bajista, no es bounce", ts)

        # La vela actual debe ser alcista (rebote)
        is_bounce = float(d["close"].iloc[-1]) > float(d["open"].iloc[-1])
        # Previous candle touched or crossed below VWAP
        prev_low = float(low.iloc[-2])
        touched_vwap = prev_low <= vwap * 1.001

        if not (touched_vwap and is_bounce):
            return EntrySignal(False, f"sin rebote del VWAP ({vwap:.6g})", ts)
        if vol_ratio < vwap_vol_min:
            return EntrySignal(False, f"rebote sin volumen ({vol_ratio:.1f}× < {vwap_vol_min}×)", ts)

        entry = ask
        stop = min(float(low.iloc[-3:].min()), vwap) - a * 0.3
        risk_pct = (entry - stop) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target = entry + (entry - stop) * float(p["target_rr"])

        return EntrySignal(True, f"VWAP bounce alcista (VWAP={vwap:.6g}, vol {vol_ratio:.1f}×)", ts,
                           entry, stop, target, risk_pct, {
                               "vwap": vwap, "dist_pct": dist_to_vwap, "vol_ratio": vol_ratio,
                               "mode": "vwap_bounce", "side": "LONG",
                           })

    else:  # SHORT bounce
        if not p.get("allow_short", False):
            return EntrySignal(False, "shorts deshabilitados")
        if dist_to_vwap < -vwap_dist_max:
            return EntrySignal(False, f"precio {abs(dist_to_vwap)*100:.2f}% debajo del VWAP — sin rechazo", ts)

        is_rejection = float(d["close"].iloc[-1]) < float(d["open"].iloc[-1])
        prev_high = float(high.iloc[-2])
        touched_vwap = prev_high >= vwap * 0.999

        if not (touched_vwap and is_rejection):
            return EntrySignal(False, f"sin rechazo del VWAP ({vwap:.6g})", ts)
        if vol_ratio < vwap_vol_min:
            return EntrySignal(False, f"rechazo sin volumen ({vol_ratio:.1f}× < {vwap_vol_min}×)", ts)

        entry = bid
        stop = max(float(high.iloc[-3:].max()), vwap) + a * 0.3
        risk_pct = (stop - entry) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target = entry - (stop - entry) * float(p["target_rr"])

        return EntrySignal(True, f"SHORT VWAP rechazo (VWAP={vwap:.6g}, vol {vol_ratio:.1f}×)", ts,
                           entry, stop, target, risk_pct, {
                               "vwap": vwap, "dist_pct": dist_to_vwap, "vol_ratio": vol_ratio,
                               "mode": "vwap_bounce_short", "side": "SHORT",
                           })


# ------------------------------------------------------------------
# SEÑAL DE ENTRADA: Bollinger Band Scalp
# ------------------------------------------------------------------

def bollinger_scalp_signal(df: pd.DataFrame, bid: float, ask: float,
                           params: dict | None = None, direction: str = "long") -> EntrySignal:
    """
    Bollinger Band scalp: precio toca la banda y revierte.

    LONG: precio toca banda inferior + RSI < 35 → compra
    SHORT: precio toca banda superior + RSI > 65 → venta
    """
    p = merged_params(params)
    d = prepare(df).iloc[:-1]
    if len(d) < 60:
        return EntrySignal(False, "datos insuficientes para Bollinger")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    close = d["close"]
    last_close = float(close.iloc[-1])
    ts = d["ts"].iloc[-1].isoformat()

    a = float(atr(d).iloc[-1])
    atr_pct = a / last_close if last_close > 0 else 0
    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo para Bollinger", ts)

    # Bollinger Bands (20, 2)
    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    upper = sma20 + 2 * std20
    lower = sma20 - 2 * std20

    bb_upper = float(upper.iloc[-1])
    bb_lower = float(lower.iloc[-1])
    bb_mid = float(sma20.iloc[-1])

    if pd.isna(bb_upper) or pd.isna(bb_lower):
        return EntrySignal(False, "datos insuficientes para Bollinger bands", ts)

    # RSI
    rsi_val = float(_rsi(close, int(p["rsi_period"])).iloc[-1])

    # Spread check
    mid = (bid + ask) / 2
    spread = (ask - bid) / mid if mid > 0 else 0
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    # Volume
    avg_vol = float(d["volume"].iloc[-21:-1].mean())
    last_vol = float(d["volume"].iloc[-1])
    vol_ratio = last_vol / avg_vol if avg_vol > 0 else 1

    # Relaxed thresholds when high_confidence
    bb_rsi_long = p.get("_bb_rsi_long", 35)
    bb_rsi_short = p.get("_bb_rsi_short", 65)

    if direction == "long":
        # Precio tocó o cruzó la banda inferior Y está rebotando
        prev_low = float(d["low"].iloc[-2])
        touched_lower = prev_low <= bb_lower * 1.002  # within 0.2% of lower band
        is_bounce = last_close > float(d["open"].iloc[-1])  # vela alcista

        if not touched_lower:
            return EntrySignal(False, f"precio no tocó banda inferior ({bb_lower:.6g})", ts)
        if rsi_val > bb_rsi_long:
            return EntrySignal(False, f"RSI {rsi_val:.0f} > {bb_rsi_long:.0f} — sin sobreventa", ts)
        if not is_bounce:
            return EntrySignal(False, "sin rebote (vela no es alcista)", ts)

        entry = ask
        stop = min(float(d["low"].iloc[-3:].min()), bb_lower) - a * 0.2
        risk_pct = (entry - stop) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        # Target: midline (SMA20) — conservative but high probability
        target_bb = bb_mid
        target_rr = entry + (entry - stop) * float(p["target_rr"])
        target = min(target_bb, target_rr)  # whichever is closer

        return EntrySignal(True, f"Bollinger bounce inferior (RSI={rsi_val:.0f}, vol {vol_ratio:.1f}×)", ts,
                           entry, stop, target, risk_pct, {
                               "bb_lower": bb_lower, "bb_mid": bb_mid, "bb_upper": bb_upper,
                               "rsi": rsi_val, "vol_ratio": vol_ratio,
                               "mode": "bollinger_long", "side": "LONG",
                           })

    else:  # SHORT
        if not p.get("allow_short", False):
            return EntrySignal(False, "shorts deshabilitados")

        prev_high = float(d["high"].iloc[-2])
        touched_upper = prev_high >= bb_upper * 0.998
        is_rejection = last_close < float(d["open"].iloc[-1])  # vela bajista

        if not touched_upper:
            return EntrySignal(False, f"precio no tocó banda superior ({bb_upper:.6g})", ts)
        if rsi_val < bb_rsi_short:
            return EntrySignal(False, f"RSI {rsi_val:.0f} < {bb_rsi_short:.0f} — sin sobrecompra", ts)
        if not is_rejection:
            return EntrySignal(False, "sin rechazo (vela no es bajista)", ts)

        entry = bid
        stop = max(float(d["high"].iloc[-3:].max()), bb_upper) + a * 0.2
        risk_pct = (stop - entry) / entry
        risk_pct = min(max(risk_pct, p["min_risk_pct"]), p["max_risk_pct"])
        target_bb = bb_mid
        target_rr = entry - (stop - entry) * float(p["target_rr"])
        target = max(target_bb, target_rr)

        return EntrySignal(True, f"SHORT Bollinger rechazo superior (RSI={rsi_val:.0f}, vol {vol_ratio:.1f}×)", ts,
                           entry, stop, target, risk_pct, {
                               "bb_lower": bb_lower, "bb_mid": bb_mid, "bb_upper": bb_upper,
                               "rsi": rsi_val, "vol_ratio": vol_ratio,
                               "mode": "bollinger_short", "side": "SHORT",
                           })


# ------------------------------------------------------------------
# VENTANAS HORARIAS
# ------------------------------------------------------------------

def is_active_window(hour_utc: int, params: dict | None = None) -> tuple[bool, str]:
    """
    Verifica si la hora actual cae dentro de una ventana horaria activa.
    Retorna (is_active, reason).
    """
    p = merged_params(params)
    if not p.get("enforce_windows", True):
        return True, "ventanas desactivadas"

    windows = p.get("active_windows_utc", [])
    for start, end in windows:
        if start <= end:
            if start <= hour_utc < end:
                return True, f"ventana activa {start:02d}:00–{end:02d}:00 UTC"
        else:  # Cruza medianoche (ej: 22-02)
            if hour_utc >= start or hour_utc < end:
                return True, f"ventana activa {start:02d}:00–{end:02d}:00 UTC"

    return False, f"fuera de ventana horaria ({hour_utc:02d}:00 UTC)"


# ------------------------------------------------------------------
# SEÑAL DE ENTRADA: RSI(7) reversión
# ------------------------------------------------------------------

def _rsi(series: pd.Series, period: int = 7) -> pd.Series:
    """RSI estándar sobre una serie de precios."""
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def rsi_entry_signal(df: pd.DataFrame, bid: float, ask: float,
                     params: dict | None = None) -> EntrySignal:
    """
    Señal de entrada por RSI(7) reversión.
    Reglas:
      - RSI baja de oversold (20) y vuelve a cruzar arriba → compra
      - Solo a favor de la tendencia de la última hora (EMA50 en 1m ≈ 50 min)
      - Stop detrás del mínimo reciente (últimas 5 velas)
      - Target: risk × rsi_target_rr (default 1.5)
    """
    p = merged_params(params)
    d = prepare(df).iloc[:-1]  # solo cerradas
    period = int(p["rsi_period"])

    if len(d) < max(period + 5, 60):
        return EntrySignal(False, "datos insuficientes para RSI")
    if bid <= 0 or ask <= 0:
        return EntrySignal(False, "sin cotización")

    close = d["close"]
    rsi = _rsi(close, period)
    rsi_now = float(rsi.iloc[-1])
    rsi_prev = float(rsi.iloc[-2])
    rsi_prev2 = float(rsi.iloc[-3]) if len(rsi) > 2 else rsi_prev
    ts = d["ts"].iloc[-1].isoformat()

    a = float(atr(d).iloc[-1])
    last_close = float(close.iloc[-1])
    atr_pct = a / last_close if last_close > 0 else 0

    if atr_pct < p["min_atr_pct"]:
        return EntrySignal(False, f"ATR {atr_pct * 100:.3f}% muy bajo para RSI", ts)

    # Cruce de oversold: RSI estaba abajo de 20 y ahora está arriba
    oversold = float(p["rsi_oversold"])
    crossed_up = (rsi_prev <= oversold or rsi_prev2 <= oversold) and rsi_now > oversold

    if not crossed_up:
        return EntrySignal(False, f"RSI({period}) = {rsi_now:.1f}, sin cruce de sobreventa", ts)

    # Tendencia: EMA20 como filtro suave (en RSI mode buscamos rebotes,
    # así que usamos EMA más corta para no bloquear todo en mercados bajistas)
    e20 = float(ema(close, 20).iloc[-1])
    # Solo bloquear si el precio está MUY por debajo de EMA20 (> 1 ATR)
    if last_close < e20 - a * 1.5:
        return EntrySignal(False, f"RSI cruzó pero precio muy debajo de EMA20 (caída fuerte)", ts)

    # Spread
    mid = (bid + ask) / 2
    spread = (ask - bid) / mid
    if spread > p["max_spread_pct"]:
        return EntrySignal(False, f"spread {spread * 100:.3f}% demasiado alto", ts)

    # Stop: mínimo de las últimas 5 velas
    recent_low = float(d["low"].iloc[-5:].min())
    risk_pct = float(min(max((ask - recent_low) / ask, p["min_risk_pct"]), p["max_risk_pct"]))

    entry = ask
    stop = recent_low
    rr = float(p.get("rsi_target_rr", 1.5))
    target = entry + (entry - stop) * rr

    return EntrySignal(True, f"RSI({period}) cruce sobreventa {rsi_prev:.0f}→{rsi_now:.0f}", ts,
                       entry, stop, target, risk_pct, {
                           "rsi_now": rsi_now, "rsi_prev": rsi_prev, "ema50": e50,
                           "recent_low": recent_low, "spread": spread, "mode": "rsi",
                       })


# ------------------------------------------------------------------
# SELECCIÓN AUTOMÁTICA DE MODO
# ------------------------------------------------------------------

def select_scalper_mode(df: pd.DataFrame, params: dict | None = None,
                        fear_greed: int | None = None) -> str:
    """
    Selecciona el modo del scalper según el régimen del mercado.
    - "both" intenta RSI primero, luego momentum como fallback
    - Fear & Greed < 25 → both (RSI preferred, momentum allowed with strong signal)
    - ADX alto (> threshold) → momentum breakout (mercado tendencial)
    - ADX bajo → rsi (mercado en rango)
    """
    p = merged_params(params)
    mode = p.get("scalper_mode", "auto")
    if mode in ("momentum", "rsi", "both"):
        return mode

    # In fear markets, try both: RSI preferred but allow momentum with strong signals
    if fear_greed is not None and fear_greed < 25:
        return "both"

    # Auto: decidir por ADX
    d = prepare(df).iloc[:-1]
    if len(d) < 30:
        return "momentum"

    d5 = resample_5m(d)
    adx_val, pdi, mdi = adx(d5)
    threshold = float(p.get("adx_momentum_threshold", 25))

    return "momentum" if adx_val >= threshold else "rsi"


def scalper_entry(df: pd.DataFrame, bid: float, ask: float,
                  params: dict | None = None, force_mode: str | None = None,
                  fear_greed: int | None = None,
                  bias_direction: str = "neutral",
                  high_confidence: bool = False) -> EntrySignal:
    """
    Punto de entrada unificado del scalper: selecciona modo, intenta la
    dirección del bias PRIMERO.

    Prioridad según bias_direction:
    - "long":    LONG signals primero, SHORT como fallback
    - "short":   SHORT signals primero, LONG como fallback
    - "neutral": intenta ambos, LONG primero

    Mode "both": tries RSI + momentum en la dirección del bias.
    """
    p = merged_params(params)
    mode = force_mode or select_scalper_mode(df, p, fear_greed=fear_greed)
    allow_short = p.get("allow_short", False)

    # Auto-learning: skip strategies that have been disabled due to 0% win rate
    disabled = set(p.get("disabled_strategies", []))

    # When score ≥85, relax entry thresholds to catch more opportunities
    if high_confidence:
        p = dict(p)  # copy to avoid mutating
        p["volume_mult"] = max(p["volume_mult"] * 0.7, 1.0)      # 1.5→1.05 or 1.2→1.0
        p["max_chase_pct"] = p["max_chase_pct"] * 1.5             # allow more chase
        p["max_extension_atr"] = p["max_extension_atr"] * 1.3     # allow more extension
        p["_vwap_vol_ratio"] = 1.0                                # VWAP bounce: 1.2→1.0 (still needs volume)
        p["_bb_rsi_long"] = 38                                    # Bollinger: RSI<35→RSI<38 (not too relaxed)
        p["_bb_rsi_short"] = 62                                   # Bollinger: RSI>65→RSI>62
        p["_vwap_dist_pct"] = 0.002                               # VWAP distance: 0.1%→0.2%

    def _try_longs() -> EntrySignal | None:
        # 1. ORB breakout (highest conviction — consolidation → explosion)
        if "orb_breakout" not in disabled:
            orb_sig = orb_entry_signal(df, bid, ask, p, direction="long")
            if orb_sig.ok:
                return orb_sig

        # 2. VWAP bounce
        if "vwap_bounce" not in disabled:
            vwap_sig = vwap_bounce_signal(df, bid, ask, p, direction="long")
            if vwap_sig.ok:
                return vwap_sig

        # 3. Trend pullback (catch continuations after breakout)
        if "trend_pullback" not in disabled:
            tp_sig = trend_pullback_signal(df, bid, ask, p, direction="long")
            if tp_sig.ok:
                return tp_sig

        # 4. Bollinger band bounce
        if "bollinger_bounce" not in disabled:
            bb_sig = bollinger_scalp_signal(df, bid, ask, p, direction="long")
            if bb_sig.ok:
                return bb_sig

        # 5. RSI oversold reversal
        if "rsi_cross" not in disabled and mode in ("both", "rsi"):
            rsi_sig = rsi_entry_signal(df, bid, ask, p)
            if rsi_sig.ok:
                return rsi_sig

        # 6. Momentum breakout
        if mode in ("both", "momentum"):
            mom_sig = entry_signal(df, bid, ask, p)
            if mom_sig.ok:
                return mom_sig
            return mom_sig  # rejection reason

        return EntrySignal(False, "sin señal LONG (ORB/VWAP/pullback/BB/RSI/momentum)")

    def _try_shorts() -> EntrySignal | None:
        if not allow_short:
            return None

        # 1. ORB breakout SHORT
        if "orb_breakout" not in disabled:
            orb_sig = orb_entry_signal(df, bid, ask, p, direction="short")
            if orb_sig.ok:
                return orb_sig

        # 2. VWAP rejection
        if "vwap_bounce" not in disabled:
            vwap_sig = vwap_bounce_signal(df, bid, ask, p, direction="short")
            if vwap_sig.ok:
                return vwap_sig

        # 3. Trend pullback SHORT
        if "trend_pullback" not in disabled:
            tp_sig = trend_pullback_signal(df, bid, ask, p, direction="short")
            if tp_sig.ok:
                return tp_sig

        # 4. Bollinger band rejection
        if "bollinger_bounce" not in disabled:
            bb_sig = bollinger_scalp_signal(df, bid, ask, p, direction="short")
            if bb_sig.ok:
                return bb_sig

        # 5. Short breakdown (momentum down)
        if "momentum" not in disabled:
            short_mom = short_breakdown_signal(df, bid, ask, p)
            if short_mom.ok:
                return short_mom

        # 6. Short RSI overbought reversal
        if "rsi_cross" not in disabled:
            short_rsi = short_rsi_signal(df, bid, ask, p)
            if short_rsi.ok:
                return short_rsi

        return short_mom  # rejection reason

    def _validate_profitability(sig: EntrySignal) -> EntrySignal:
        """Reject signals where the target doesn't cover commissions (min 3× roundtrip)."""
        if not sig.ok:
            return sig
        commission_roundtrip = p["commission_per_side_pct"] * 2  # 0.2% typically
        min_target_pct = commission_roundtrip * 3  # need at least 0.6% move
        actual_target_pct = abs(sig.target - sig.entry) / sig.entry if sig.entry > 0 else 0
        if actual_target_pct < min_target_pct:
            return EntrySignal(False,
                f"target {actual_target_pct*100:.3f}% < mínimo {min_target_pct*100:.1f}% (3× comisión) — no rentable",
                sig.candle_ts)
        return sig

    # Route by bias direction — try the favored direction FIRST
    if bias_direction == "short" and allow_short:
        # Bear market: shorts first, longs as fallback
        short_sig = _try_shorts()
        if short_sig and short_sig.ok:
            return _validate_profitability(short_sig)
        long_sig = _try_longs()
        if long_sig and long_sig.ok:
            return _validate_profitability(long_sig)
        return short_sig or long_sig or EntrySignal(False, "sin señal SHORT ni LONG")

    else:
        # Bull market or neutral: longs first, shorts as fallback
        long_sig = _try_longs()
        if long_sig and long_sig.ok:
            return _validate_profitability(long_sig)
        short_sig = _try_shorts()
        if short_sig and short_sig.ok:
            return _validate_profitability(short_sig)
        return long_sig or short_sig or EntrySignal(False, "sin señal LONG ni SHORT")

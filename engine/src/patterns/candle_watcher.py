"""
Candle Watcher — Monitoreo continuo de patrones vela por vela.

Filosofía:
  El sistema observa cada cierre de vela y busca FORMACIONES DETERMINÍSTICAS
  de price action. No es un checker de RSI — es un vigilante de estructura.

Flujo:
  1. SCANNING: cada cierre de vela, escanea patrones en formación
  2. WATCHING: detectó inicio de formación → aumenta atención, registra en DB
  3. CONFIRMING: patrón casi completo → espera vela de confirmación
  4. TRIGGERED: confirmado → ejecuta (con filtros de mercado del trigger_monitor)

Patrones detectados por vela:
  - Hammer / Inverted Hammer (1 vela)
  - Engulfing bullish/bearish (2 velas)
  - Morning Star / Evening Star (3 velas)
  - Pin Bar (1 vela, mecha larga en S/R)
  - FVG formándose (3 velas)
  - Acumulación/Distribución (N velas, volumen divergente)
  - Break of Structure (BOS) — higher high after lower lows
  - Liquidity sweep + reversal

Corre cada cierre de vela (sincronizado con timeframe):
  - 1h candles: cada hora
  - 15m candles: cada 15 min (si se configura)
"""
import structlog
import numpy as np
import pandas as pd
from src.patterns.alert_policy import should_alert
from datetime import datetime, timezone
from dataclasses import dataclass, asdict

log = structlog.get_logger()


@dataclass
class CandleSignal:
    """Señal detectada en el análisis de velas."""
    symbol: str
    pattern: str           # nombre del patrón
    bias: str              # bullish / bearish
    stage: str             # forming / confirming / confirmed
    confidence: int        # 0-100
    entry_price: float     # precio sugerido de entrada
    stop_price: float      # stop loss sugerido
    target_price: float    # target sugerido
    volume_ratio: float    # volumen vs promedio
    details: str           # descripción legible
    timeframe: str         # timeframe donde se detectó


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _body(candle) -> float:
    return abs(float(candle["close"]) - float(candle["open"]))


def _range(candle) -> float:
    return float(candle["high"]) - float(candle["low"])


def _is_bullish(candle) -> bool:
    return float(candle["close"]) > float(candle["open"])


def _is_bearish(candle) -> bool:
    return float(candle["close"]) < float(candle["open"])


def _upper_wick(candle) -> float:
    return float(candle["high"]) - max(float(candle["close"]), float(candle["open"]))


def _lower_wick(candle) -> float:
    return min(float(candle["close"]), float(candle["open"])) - float(candle["low"])


# ============================================================
# DETECCIÓN DE PATRONES DE VELA
# ============================================================

def detect_hammer(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Hammer: vela con lower wick ≥2× del body, upper wick pequeña.
    Señal bullish en tendencia bajista.
    Requiere: las últimas 3+ velas bajistas antes del hammer.
    """
    if len(candles) < 5:
        return None

    c = candles[-1]
    body = _body(c)
    rng = _range(c)
    lower_w = _lower_wick(c)
    upper_w = _upper_wick(c)

    if rng < atr * 0.3:  # vela muy pequeña, ignorar
        return None

    # Hammer: lower wick ≥ 2× body, upper wick < 30% del rango
    if lower_w >= body * 2 and upper_w < rng * 0.3 and body > 0:
        # Verificar contexto bajista (3+ velas previas cayendo)
        prev_closes = [float(candles[i]["close"]) for i in range(-5, -1)]
        downtrend = sum(1 for i in range(1, len(prev_closes)) if prev_closes[i] < prev_closes[i-1])

        if downtrend >= 2:
            close = float(c["close"])
            stop = float(c["low"]) - atr * 0.2
            target = close + (close - stop) * 2  # 2R target

            return CandleSignal(
                symbol="", pattern="Hammer", bias="bullish", stage="confirmed",
                confidence=65 + min(15, downtrend * 5),
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0, details=f"Hammer con mecha inferior {lower_w/body:.1f}× el cuerpo, {downtrend} velas bajistas previas",
                timeframe="",
            )

    # Inverted Hammer: upper wick ≥ 2× body, lower wick pequeña (también bullish en downtrend)
    if upper_w >= body * 2 and lower_w < rng * 0.3 and body > 0:
        prev_closes = [float(candles[i]["close"]) for i in range(-5, -1)]
        downtrend = sum(1 for i in range(1, len(prev_closes)) if prev_closes[i] < prev_closes[i-1])

        if downtrend >= 2:
            close = float(c["close"])
            stop = float(c["low"]) - atr * 0.2
            target = close + (close - stop) * 2

            return CandleSignal(
                symbol="", pattern="Inverted Hammer", bias="bullish", stage="confirmed",
                confidence=60 + min(10, downtrend * 5),
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0, details=f"Martillo invertido con mecha superior {upper_w/body:.1f}× el cuerpo",
                timeframe="",
            )

    return None


def detect_shooting_star(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Shooting Star: vela con upper wick ≥2× del body, lower wick pequeña.
    Señal bearish en tendencia alcista.
    """
    if len(candles) < 5:
        return None

    c = candles[-1]
    body = _body(c)
    rng = _range(c)
    upper_w = _upper_wick(c)
    lower_w = _lower_wick(c)

    if rng < atr * 0.3:
        return None

    if upper_w >= body * 2 and lower_w < rng * 0.3 and body > 0:
        prev_closes = [float(candles[i]["close"]) for i in range(-5, -1)]
        uptrend = sum(1 for i in range(1, len(prev_closes)) if prev_closes[i] > prev_closes[i-1])

        if uptrend >= 2:
            close = float(c["close"])
            stop = float(c["high"]) + atr * 0.2
            target = close - (stop - close) * 2

            return CandleSignal(
                symbol="", pattern="Shooting Star", bias="bearish", stage="confirmed",
                confidence=65 + min(15, uptrend * 5),
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0, details=f"Estrella fugaz con mecha {upper_w/body:.1f}× el cuerpo, {uptrend} velas alcistas previas",
                timeframe="",
            )

    return None


def detect_engulfing(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Engulfing: la última vela envuelve completamente el cuerpo de la anterior.
    Bullish engulfing en downtrend, bearish engulfing en uptrend.
    """
    if len(candles) < 5:
        return None

    curr = candles[-1]
    prev = candles[-2]

    curr_open = float(curr["open"])
    curr_close = float(curr["close"])
    prev_open = float(prev["open"])
    prev_close = float(prev["close"])

    curr_body = abs(curr_close - curr_open)
    prev_body = abs(prev_close - prev_open)

    if curr_body < atr * 0.3 or prev_body < atr * 0.1:
        return None

    # Bullish engulfing: prev bearish, curr bullish, curr body wraps prev body
    if _is_bearish(prev) and _is_bullish(curr):
        if curr_open <= prev_close and curr_close >= prev_open:
            # Check downtrend context
            closes = [float(candles[i]["close"]) for i in range(-5, -2)]
            downtrend = sum(1 for i in range(1, len(closes)) if closes[i] < closes[i-1])

            if downtrend >= 2:
                stop = min(float(curr["low"]), float(prev["low"])) - atr * 0.2
                target = curr_close + (curr_close - stop) * 2
                vol_prev = float(prev.get("volume", 0))
                vol_curr = float(curr.get("volume", 0))
                vol_increase = vol_curr / vol_prev if vol_prev > 0 else 1

                return CandleSignal(
                    symbol="", pattern="Bullish Engulfing", bias="bullish", stage="confirmed",
                    confidence=70 + min(10, int(vol_increase * 3)),
                    entry_price=curr_close, stop_price=stop, target_price=target,
                    volume_ratio=vol_increase,
                    details=f"Envolvente alcista, cuerpo {curr_body/prev_body:.1f}× la vela anterior, vol {vol_increase:.1f}×",
                    timeframe="",
                )

    # Bearish engulfing: prev bullish, curr bearish, curr body wraps prev body
    if _is_bullish(prev) and _is_bearish(curr):
        if curr_open >= prev_close and curr_close <= prev_open:
            closes = [float(candles[i]["close"]) for i in range(-5, -2)]
            uptrend = sum(1 for i in range(1, len(closes)) if closes[i] > closes[i-1])

            if uptrend >= 2:
                stop = max(float(curr["high"]), float(prev["high"])) + atr * 0.2
                target = curr_close - (stop - curr_close) * 2
                vol_prev = float(prev.get("volume", 0))
                vol_curr = float(curr.get("volume", 0))
                vol_increase = vol_curr / vol_prev if vol_prev > 0 else 1

                return CandleSignal(
                    symbol="", pattern="Bearish Engulfing", bias="bearish", stage="confirmed",
                    confidence=70 + min(10, int(vol_increase * 3)),
                    entry_price=curr_close, stop_price=stop, target_price=target,
                    volume_ratio=vol_increase,
                    details=f"Envolvente bajista, cuerpo {curr_body/prev_body:.1f}× la vela anterior",
                    timeframe="",
                )

    return None


def detect_morning_evening_star(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Morning Star (bullish) / Evening Star (bearish): patrón de 3 velas.
    Morning Star: bearish grande → doji/small → bullish grande
    Evening Star: bullish grande → doji/small → bearish grande
    """
    if len(candles) < 5:
        return None

    c1 = candles[-3]  # primera vela
    c2 = candles[-2]  # vela del medio (pequeña)
    c3 = candles[-1]  # última vela

    body1 = _body(c1)
    body2 = _body(c2)
    body3 = _body(c3)

    if body1 < atr * 0.3 or body3 < atr * 0.3:
        return None
    if body2 > min(body1, body3) * 0.5:  # medio debe ser pequeño
        return None

    # Morning Star: c1 bearish, c2 small, c3 bullish, c3 closes above c1 midpoint
    if _is_bearish(c1) and _is_bullish(c3):
        c1_mid = (float(c1["open"]) + float(c1["close"])) / 2
        if float(c3["close"]) >= c1_mid:
            close = float(c3["close"])
            stop = min(float(c2["low"]), float(c1["low"])) - atr * 0.2
            target = close + (close - stop) * 2

            return CandleSignal(
                symbol="", pattern="Morning Star", bias="bullish", stage="confirmed",
                confidence=75,
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0,
                details="Estrella de la mañana: patrón de reversión alcista de 3 velas",
                timeframe="",
            )

    # Evening Star: c1 bullish, c2 small, c3 bearish, c3 closes below c1 midpoint
    if _is_bullish(c1) and _is_bearish(c3):
        c1_mid = (float(c1["open"]) + float(c1["close"])) / 2
        if float(c3["close"]) <= c1_mid:
            close = float(c3["close"])
            stop = max(float(c2["high"]), float(c1["high"])) + atr * 0.2
            target = close - (stop - close) * 2

            return CandleSignal(
                symbol="", pattern="Evening Star", bias="bearish", stage="confirmed",
                confidence=75,
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0,
                details="Estrella vespertina: patrón de reversión bajista de 3 velas",
                timeframe="",
            )

    return None


def detect_break_of_structure(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Break of Structure (BOS): cambio de estructura de mercado.
    Bullish BOS: en downtrend, precio hace higher high (rompe último swing high)
    Bearish BOS: en uptrend, precio hace lower low (rompe último swing low)
    """
    if len(candles) < 20:
        return None

    # Find swing highs and lows in last 20 candles
    highs = []
    lows = []
    for i in range(2, len(candles) - 2):
        h = float(candles[i]["high"])
        l = float(candles[i]["low"])
        if h >= float(candles[i-1]["high"]) and h >= float(candles[i+1]["high"]) and \
           h >= float(candles[i-2]["high"]) and (i + 2 >= len(candles) or h >= float(candles[i+2]["high"])):
            highs.append({"price": h, "idx": i})
        if l <= float(candles[i-1]["low"]) and l <= float(candles[i+1]["low"]) and \
           l <= float(candles[i-2]["low"]) and (i + 2 >= len(candles) or l <= float(candles[i+2]["low"])):
            lows.append({"price": l, "idx": i})

    if len(highs) < 2 or len(lows) < 2:
        return None

    last_candle = candles[-1]
    close = float(last_candle["close"])

    # Bullish BOS: lower lows → then close above last swing high
    last_swing_high = highs[-1]["price"]
    if len(lows) >= 2:
        lower_lows = lows[-1]["price"] < lows[-2]["price"]
        if lower_lows and close > last_swing_high:
            stop = lows[-1]["price"] - atr * 0.3
            target = close + (close - stop) * 2

            return CandleSignal(
                symbol="", pattern="BOS Alcista", bias="bullish", stage="confirmed",
                confidence=72,
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0,
                details=f"Break of Structure alcista: rompió swing high {last_swing_high:.6g} después de lower lows",
                timeframe="",
            )

    # Bearish BOS: higher highs → then close below last swing low
    last_swing_low = lows[-1]["price"]
    if len(highs) >= 2:
        higher_highs = highs[-1]["price"] > highs[-2]["price"]
        if higher_highs and close < last_swing_low:
            stop = highs[-1]["price"] + atr * 0.3
            target = close - (stop - close) * 2

            return CandleSignal(
                symbol="", pattern="BOS Bajista", bias="bearish", stage="confirmed",
                confidence=72,
                entry_price=close, stop_price=stop, target_price=target,
                volume_ratio=0,
                details=f"Break of Structure bajista: rompió swing low {last_swing_low:.6g} después de higher highs",
                timeframe="",
            )

    return None


def detect_fvg_entry(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Fair Value Gap con retrace — entrada cuando precio vuelve al gap.
    Busca FVGs recientes (últimas 10 velas) y verifica si el precio actual
    está retrazando hacia uno.
    """
    if len(candles) < 12:
        return None

    # Buscar FVGs en las últimas 10 velas
    fvgs = []
    for i in range(2, min(12, len(candles))):
        h_i2 = float(candles[-i-2]["high"])
        l_i2 = float(candles[-i-2]["low"])
        h_i = float(candles[-i]["high"])
        l_i = float(candles[-i]["low"])
        c_mid = candles[-i-1]
        body_mid = _body(c_mid)
        range_mid = _range(c_mid)
        body_ratio = body_mid / range_mid if range_mid > 0 else 0

        # Bullish FVG: gap between candle[i-2].high and candle[i].low
        if l_i > h_i2 and body_ratio > 0.5:
            gap_size = l_i - h_i2
            if gap_size >= atr * 0.2:
                fvgs.append({
                    "direction": "bullish",
                    "top": l_i,
                    "bottom": h_i2,
                    "midpoint": (l_i + h_i2) / 2,
                    "size": gap_size,
                    "age": i,
                })

        # Bearish FVG
        if h_i < l_i2 and body_ratio > 0.5:
            gap_size = l_i2 - h_i
            if gap_size >= atr * 0.2:
                fvgs.append({
                    "direction": "bearish",
                    "top": l_i2,
                    "bottom": h_i,
                    "midpoint": (l_i2 + h_i) / 2,
                    "size": gap_size,
                    "age": i,
                })

    if not fvgs:
        return None

    close = float(candles[-1]["close"])

    # Check if price is retracing INTO a FVG
    for fvg in fvgs:
        if fvg["direction"] == "bullish":
            # Price should be at or inside the FVG (retracing down)
            if fvg["bottom"] <= close <= fvg["top"]:
                stop = fvg["bottom"] - atr * 0.3
                target = close + (close - stop) * 2.5

                return CandleSignal(
                    symbol="", pattern="FVG Retrace", bias="bullish", stage="confirmed",
                    confidence=68 + min(12, int(fvg["size"] / atr * 10)),
                    entry_price=fvg["midpoint"], stop_price=stop, target_price=target,
                    volume_ratio=0,
                    details=f"Retrace a FVG alcista ({fvg['bottom']:.6g}-{fvg['top']:.6g}), age={fvg['age']} velas",
                    timeframe="",
                )

        elif fvg["direction"] == "bearish":
            if fvg["bottom"] <= close <= fvg["top"]:
                stop = fvg["top"] + atr * 0.3
                target = close - (stop - close) * 2.5

                return CandleSignal(
                    symbol="", pattern="FVG Retrace", bias="bearish", stage="confirmed",
                    confidence=68 + min(12, int(fvg["size"] / atr * 10)),
                    entry_price=fvg["midpoint"], stop_price=stop, target_price=target,
                    volume_ratio=0,
                    details=f"Retrace a FVG bajista ({fvg['bottom']:.6g}-{fvg['top']:.6g}), age={fvg['age']} velas",
                    timeframe="",
                )

    return None


def detect_accumulation(candles: list[dict], atr: float) -> CandleSignal | None:
    """
    Acumulación: rango estrecho con volumen creciente → señal de breakout inminente.
    Busca N velas consecutivas donde el rango se contrae pero el volumen sube.
    """
    if len(candles) < 10:
        return None

    # Últimas 8 velas: medir contracción de rango + expansión de volumen
    recent = candles[-8:]
    ranges = [_range(c) for c in recent]
    volumes = [float(c.get("volume", 0)) for c in recent]

    if not all(v > 0 for v in volumes):
        return None

    # Range contracting? (first half avg > second half avg)
    first_half_range = np.mean(ranges[:4])
    second_half_range = np.mean(ranges[4:])

    # Volume expanding?
    first_half_vol = np.mean(volumes[:4])
    second_half_vol = np.mean(volumes[4:])

    range_contracting = second_half_range < first_half_range * 0.7  # 30% contracción
    vol_expanding = second_half_vol > first_half_vol * 1.3  # 30% expansión

    if range_contracting and vol_expanding:
        close = float(candles[-1]["close"])
        # Determine bias from EMA direction
        closes = [float(c["close"]) for c in candles[-20:]] if len(candles) >= 20 else [float(c["close"]) for c in candles]
        ema_fast = np.mean(closes[-5:])
        ema_slow = np.mean(closes[-15:]) if len(closes) >= 15 else np.mean(closes)

        bias = "bullish" if ema_fast > ema_slow else "bearish"

        if bias == "bullish":
            stop = min(float(c["low"]) for c in recent) - atr * 0.2
            target = close + (close - stop) * 2.5
        else:
            stop = max(float(c["high"]) for c in recent) + atr * 0.2
            target = close - (stop - close) * 2.5

        contraction_pct = (1 - second_half_range / first_half_range) * 100
        vol_expansion_pct = (second_half_vol / first_half_vol - 1) * 100

        return CandleSignal(
            symbol="", pattern="Acumulación", bias=bias, stage="forming",
            confidence=60,
            entry_price=close, stop_price=stop, target_price=target,
            volume_ratio=second_half_vol / first_half_vol,
            details=f"Rango contrayéndose {contraction_pct:.0f}%, volumen expandiéndose {vol_expansion_pct:.0f}% — breakout inminente",
            timeframe="",
        )

    return None


# ============================================================
# ORQUESTADOR DE ESCANEO
# ============================================================

ALL_DETECTORS = [
    detect_hammer,
    detect_shooting_star,
    detect_engulfing,
    detect_morning_evening_star,
    detect_break_of_structure,
    detect_fvg_entry,
    detect_accumulation,
]


def scan_candles(candles: list[dict], atr: float, symbol: str, timeframe: str) -> list[CandleSignal]:
    """
    Ejecuta todos los detectores sobre las velas y retorna señales encontradas.
    Diseñado para correr en cada cierre de vela.
    """
    if len(candles) < 5 or atr <= 0:
        return []

    signals = []
    avg_vol = np.mean([float(c.get("volume", 0)) for c in candles[-21:-1]]) if len(candles) >= 21 else 1
    last_vol = float(candles[-1].get("volume", 0))
    vol_ratio = last_vol / avg_vol if avg_vol > 0 else 1

    for detector in ALL_DETECTORS:
        try:
            signal = detector(candles, atr)
            if signal:
                signal.symbol = symbol
                signal.timeframe = timeframe
                signal.volume_ratio = vol_ratio if signal.volume_ratio == 0 else signal.volume_ratio
                signals.append(signal)
        except Exception as e:
            log.warning("candle_detector_error", detector=detector.__name__, symbol=symbol, error=str(e))

    return signals


# ============================================================
# JOB PRINCIPAL — corre cada cierre de vela
# ============================================================

async def run_candle_watcher() -> None:
    """
    Job principal: escanea todos los símbolos del universo en busca de
    patrones de vela y crea/actualiza triggers.

    Corre sincronizado con el cierre de vela (cada hora para 1h TF).
    """
    from src.core.db import get_db
    from src.core.config import DBConfig

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    # Market context (shared)
    try:
        fg_rows = await db.select("features", ["fear_greed", "regime", "rsi"],
                                   {"symbol": "BTC/USDT"}, order_by="-ts", limit=1)
        fg = int(fg_rows[0].get("fear_greed", 50)) if fg_rows else 50
        regime = fg_rows[0].get("regime", "neutral") if fg_rows else "neutral"
    except Exception:
        fg, regime = 50, "neutral"

    total_signals = 0

    for pool_name in cfg.enabled_pools():
        pool_cfg = cfg.pool(pool_name)
        universe = pool_cfg.get("universe", [])
        timeframe = pool_cfg.get("timeframe", "1h")
        stops_cfg = pool_cfg.get("stops", {})

        for symbol in universe:
            try:
                # Obtener últimas 50 velas
                rows = await db.select(
                    "ohlcv",
                    filters={"symbol": symbol, "timeframe": timeframe},
                    order_by="-ts",
                    limit=50,
                )
                if len(rows) < 20:
                    continue

                candles = sorted(rows, key=lambda c: c["ts"])

                # Calcular ATR
                atr_vals = []
                for i in range(1, min(15, len(candles))):
                    c = candles[i]
                    p = candles[i - 1]
                    tr = max(
                        float(c["high"]) - float(c["low"]),
                        abs(float(c["high"]) - float(p["close"])),
                        abs(float(c["low"]) - float(p["close"]))
                    )
                    atr_vals.append(tr)
                atr = float(np.mean(atr_vals)) if atr_vals else 0

                if atr <= 0:
                    continue

                # Escanear patrones
                signals = scan_candles(candles, atr, symbol, timeframe)

                for signal in signals:
                    # Filtro de mercado: no crear triggers bullish en extreme fear
                    if signal.bias == "bullish" and fg < 15 and regime == "risk_off":
                        log.debug("candle_signal_filtered_market", symbol=symbol, pattern=signal.pattern,
                                  reason=f"F&G={fg} risk_off")
                        continue

                    # Verificar que no existe trigger RECIENTE para este patrón+símbolo
                    # (any status — watching, triggered, expired — within last 6h)
                    # Filter to last 6 hours (en la base: antes se traía todo el historial del patrón)
                    cutoff = (datetime.now(timezone.utc) - pd.Timedelta(hours=6))
                    all_recent = (db.client.table("pattern_triggers").select("id,created_at")
                                  .eq("symbol", symbol).eq("pattern_name", signal.pattern)
                                  .gte("created_at", cutoff.isoformat()).limit(1).execute().data) or []
                    recent_triggers = [
                        t for t in (all_recent or [])
                        if pd.to_datetime(t.get("created_at", "2000-01-01"), utc=True).to_pydatetime() > cutoff
                    ]
                    if recent_triggers:
                        continue  # already detected this pattern recently

                    # Determinar acción — candle_watcher solo crea ALERT_ONLY
                    # La ejecución la decide el trigger_monitor con sus filtros de mercado
                    action = "ALERT_ONLY"

                    stop_mult = stops_cfg.get("atr_stop_multiplier", 2.5)
                    target_mult = stops_cfg.get("atr_target_multiplier", 4.0)

                    trigger = {
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "pattern_name": signal.pattern,
                        "bias": signal.bias,
                        "confirmation_rule": signal.details,
                        "trigger_type": "price_touch" if signal.stage == "forming" else "breakout_above" if signal.bias == "bullish" else "breakout_below",
                        "trigger_price": signal.entry_price,
                        "trigger_rsi": None,
                        "require_volume": True,
                        "action": action,
                        "pool": pool_name,
                        "max_capital_usd": 25,
                        "stop_atr_mult": stop_mult,
                        "target_atr_mult": target_mult,
                        "status": "triggered",
                        "trigger_detail": signal.details,
                        "triggered_at": _utc_now_iso(),
                        "expires_at": datetime.fromtimestamp(
                            datetime.now(timezone.utc).timestamp() + 12 * 3600,
                            tz=timezone.utc
                        ).isoformat(),
                        "created_by": "candle_watcher",
                    }

                    await db.insert("pattern_triggers", trigger)
                    total_signals += 1

                    # Only create alert for very high-confidence signals (≥90)
                    # Lower signals are in the patterns table but don't clutter the bell
                    # ...y solo si el patrón tiene ventaja validada (alert_policy): la "confianza" no está medida.
                    if signal.confidence >= 90 and should_alert(signal.pattern, signal.bias):
                        emoji = "🟢" if signal.bias == "bullish" else "🔴"
                        await db.insert("alerts", {
                            "level": "info",
                            "category": "pattern",
                            "title": f"{emoji} {signal.pattern} · {symbol}",
                            "message": f"{signal.details} | Confianza: {signal.confidence}%",
                            "metadata": {
                                "symbol": symbol,
                                "pattern": signal.pattern,
                                "bias": signal.bias,
                            "confidence": signal.confidence,
                            "href": f"/charts?symbol={symbol}",
                        },
                    })

                    log.info("candle_signal_detected",
                             symbol=symbol, pattern=signal.pattern, bias=signal.bias,
                             stage=signal.stage, confidence=signal.confidence,
                             action=action, vol_ratio=round(signal.volume_ratio, 1))

            except Exception as e:
                log.error("candle_watcher_symbol_failed", symbol=symbol, error=str(e))

    if total_signals > 0:
        log.info("candle_watcher_done", signals=total_signals, fg=fg, regime=regime)

"""
Adaptive Monitor — Decide la frecuencia de monitoreo de cada activo.

Concepto:
  El sistema NO trata todos los activos igual. Un activo puede estar en
  diferentes "modos de atención" según lo que el mercado muestra:

  IDLE (1h)      → Sin señales. Monitoreo estándar cada cierre de vela 1h.
  WATCHING (15m) → Patrón en formación detectado. Aumenta frecuencia a 15m.
  ACTIVE (5m)    → Patrón confirmándose. Monitoreo cada 5 min.
  SCALPING (1m)  → Oportunidad de scalp detectada. Monitoreo cada 1 min.

Multi-layer:
  Un activo puede tener SIMULTÁNEAMENTE:
  - Una posición de medio plazo (pool=tactical, TF=1h)
  - Una sesión de scalping activa (pool=scalper, TF=1m)

  Esto permite:
  - Mantener BTC en cartera por semanas (swing trade, 4h)
  - Operar BTC en scalping cuando hay volatilidad (1m)
  - Sin conflicto, porque son pools y timeframes distintos

Tabla en DB: `symbol_attention`
  Tracks el modo de atención actual de cada símbolo.
"""
import structlog
from src.patterns.alert_policy import should_alert
from datetime import datetime, timezone

log = structlog.get_logger()


# Modos de atención y sus timeframes
ATTENTION_MODES = {
    "idle":     {"timeframe": "1h",  "interval_seconds": 3600, "label": "Normal"},
    "watching": {"timeframe": "15m", "interval_seconds": 900,  "label": "Observando"},
    "active":   {"timeframe": "5m",  "interval_seconds": 300,  "label": "Activo"},
    "scalping": {"timeframe": "1m",  "interval_seconds": 60,   "label": "Scalping"},
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def evaluate_attention_level(db, symbol: str, pool: str) -> dict:
    """
    Evalúa qué nivel de atención merece un símbolo basado en:
    1. ¿Hay un patrón en formación? (watching)
    2. ¿Hay un trigger activo confirmándose? (active)
    3. ¿Tiene oportunidad de scalp? (escalate a scalping)
    4. Si nada → idle

    Returns: {"mode": str, "timeframe": str, "reason": str}
    """
    # 1. Check scalper radar: si hay puntuación alta, el scalper ya lo vigila
    try:
        radar = await db.select(
            "scalper_radar", ["symbol", "score"],
            {"symbol": symbol}, order_by="-updated_at", limit=1
        )
        if radar and float(radar[0].get("score", 0)) >= 70:
            return {
                "mode": "scalping",
                "timeframe": "1m",
                "reason": f"Scalper score {radar[0]['score']}",
            }
    except Exception:
        pass

    # 2. Check triggers activos confirmándose
    try:
        watching_triggers = await db.select(
            "pattern_triggers", ["pattern_name", "trigger_type"],
            {"symbol": symbol, "status": "watching"},
        )
        if watching_triggers:
            # Si hay más de 2 triggers formándose simultáneamente → active
            if len(watching_triggers) >= 2:
                return {
                    "mode": "active",
                    "timeframe": "5m",
                    "reason": f"{len(watching_triggers)} patrones formándose",
                }
            return {
                "mode": "watching",
                "timeframe": "15m",
                "reason": f"Patrón {watching_triggers[0]['pattern_name']} en formación",
            }
    except Exception:
        pass

    # 3. Check volatility spike: si ATR actual > 2× promedio, aumentar atención
    try:
        features = await db.select(
            "features", ["atr", "volume_ratio", "adx"],
            {"symbol": symbol}, order_by="-ts", limit=1,
        )
        if features:
            vol_ratio = float(features[0].get("volume_ratio", 1))
            adx = float(features[0].get("adx", 20))

            # Alta volatilidad + volumen = algo está pasando
            if vol_ratio > 2.0 and adx > 30:
                return {
                    "mode": "watching",
                    "timeframe": "15m",
                    "reason": f"Volatilidad alta: vol_ratio={vol_ratio:.1f}×, ADX={adx:.0f}",
                }
    except Exception:
        pass

    # 4. Check if there's an open position → at least watching
    try:
        positions = await db.select("positions", ["symbol"], {"symbol": symbol, "pool": pool})
        if positions:
            return {
                "mode": "watching",
                "timeframe": "15m",
                "reason": "Posición abierta",
            }
    except Exception:
        pass

    return {
        "mode": "idle",
        "timeframe": "1h",
        "reason": "Sin señales activas",
    }


async def update_attention_levels() -> None:
    """
    Recorre el universo y actualiza el nivel de atención de cada símbolo.
    Persiste en la tabla symbol_attention para que otros jobs consulten
    a qué frecuencia deben monitorear cada activo.
    """
    from src.core.db import get_db
    from src.core.config import DBConfig

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    escalated = 0

    for pool_name in cfg.enabled_pools():
        pool_cfg = cfg.pool(pool_name)
        universe = pool_cfg.get("universe", [])

        for symbol in universe:
            try:
                attention = await evaluate_attention_level(db, symbol, pool_name)

                # Upsert en symbol_attention
                await db.upsert("symbol_attention", {
                    "symbol": symbol,
                    "pool": pool_name,
                    "mode": attention["mode"],
                    "timeframe": attention["timeframe"],
                    "reason": attention["reason"],
                    "updated_at": _utc_now_iso(),
                }, on_conflict="symbol,pool")

                if attention["mode"] != "idle":
                    escalated += 1
                    log.info("attention_escalated",
                             symbol=symbol, pool=pool_name,
                             mode=attention["mode"], reason=attention["reason"])

            except Exception as e:
                log.warning("attention_eval_failed", symbol=symbol, error=str(e))

    log.info("attention_levels_updated", escalated=escalated)


async def get_symbols_by_attention(mode: str) -> list[dict]:
    """
    Retorna los símbolos que están en un modo de atención específico.
    Usado por los jobs para saber qué monitorear a mayor frecuencia.
    """
    from src.core.db import get_db
    db = get_db()

    try:
        rows = await db.select("symbol_attention", filters={"mode": mode})
        return rows or []
    except Exception:
        return []


async def run_adaptive_scan() -> None:
    """
    Job que corre cada 5 min. Para los activos en modo watching/active/scalping,
    ejecuta un escaneo de velas con el timeframe correspondiente.

    - watching (15m): ingesta + scan con velas de 15m
    - active (5m): ingesta + scan con velas de 5m
    - scalping: delegado al scalper runtime (ya corre cada 15s)
    """
    from src.core.db import get_db
    from src.data.market_crypto import CryptoMarketData
    from src.data.market_equities import EquitiesMarketData, is_equity_symbol
    from src.patterns.candle_watcher import scan_candles
    import numpy as np

    db = get_db()

    # Solo procesar watching y active (scalping lo maneja el scalper)
    for mode in ("watching", "active"):
        config = ATTENTION_MODES[mode]
        timeframe = config["timeframe"]

        try:
            symbols = await get_symbols_by_attention(mode)
        except Exception:
            symbols = []

        if not symbols:
            continue

        # Ingestar velas del timeframe específico para estos símbolos.
        # Cripto va a Binance; acciones y ETFs a Yahoo (Binance no las tiene).
        crypto_md, equities_md = CryptoMarketData(), EquitiesMarketData()
        try:
            for row in symbols:
                symbol = row["symbol"]
                pool = row.get("pool", "tactical")
                md = equities_md if is_equity_symbol(symbol) else crypto_md

                try:
                    # Ingestar velas de este timeframe si no las tenemos
                    await md.ingest_universe([symbol], timeframe=timeframe, limit=50)

                    # Obtener velas
                    candles = await db.select(
                        "ohlcv",
                        filters={"symbol": symbol, "timeframe": timeframe},
                        order_by="-ts",
                        limit=50,
                    )
                    if len(candles) < 10:
                        continue

                    candles = sorted(candles, key=lambda c: c["ts"])

                    # ATR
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

                    # Scan
                    signals = scan_candles(candles, atr, symbol, timeframe)

                    for signal in signals:
                        if signal.stage == "confirmed" and signal.confidence >= 70:
                            # Create trigger with signal info
                            existing = await db.select(
                                "pattern_triggers", ["id"],
                                {"symbol": symbol, "pattern_name": signal.pattern, "status": "watching"},
                            )
                            if existing:
                                continue

                            await db.insert("pattern_triggers", {
                                "symbol": symbol,
                                "timeframe": timeframe,
                                "pattern_name": signal.pattern,
                                "bias": signal.bias,
                                "confirmation_rule": signal.details,
                                "trigger_type": "breakout_above" if signal.bias == "bullish" else "breakout_below",
                                "trigger_price": signal.entry_price,
                                "require_volume": True,
                                "action": "ALERT_ONLY",  # adaptive scan signals → alert first
                                "pool": pool,
                                "max_capital_usd": 25,
                                "stop_atr_mult": 2.5,
                                "target_atr_mult": 4.0,
                                "status": "triggered",
                                "triggered_at": _utc_now_iso(),
                                "trigger_detail": f"[{timeframe}] {signal.details}",
                                "expires_at": datetime.fromtimestamp(
                                    datetime.now(timezone.utc).timestamp() + 6 * 3600,
                                    tz=timezone.utc
                                ).isoformat(),
                                "created_by": "adaptive_scan",
                            })

                            # Registrado arriba (sombra). Aviso solo con ventaja validada (alert_policy).
                            if should_alert(signal.pattern, signal.bias):
                                await db.insert("alerts", {
                                    "level": "info",
                                    "category": "pattern",
                                    "title": f"[{timeframe}] {signal.pattern} · {symbol}",
                                    "message": signal.details,
                                    "metadata": {"symbol": symbol, "pattern": signal.pattern,
                                                 "href": f"/charts?symbol={symbol}"},
                                })

                            log.info("adaptive_signal", symbol=symbol, tf=timeframe,
                                     pattern=signal.pattern, confidence=signal.confidence)

                except Exception as e:
                    log.warning("adaptive_scan_symbol_failed", symbol=symbol, error=str(e))

        finally:
            await crypto_md.close()
            await equities_md.close()

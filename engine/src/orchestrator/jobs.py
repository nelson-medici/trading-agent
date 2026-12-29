"""
Jobs del scheduler.
Cada job es idempotente y loggea su estado.
Soporta múltiples pools (core, tactical) con config aislada.
"""
from src.execution.position_side import position_is_short
import uuid
from typing import Optional
import structlog
from datetime import datetime, timedelta, timezone
import pandas as pd

from src.portfolio.savings import entry_commission_from_exit

log = structlog.get_logger()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ============================================================
# HEARTBEAT
# ============================================================

# Estado de salud en memoria: lo actualizan los jobs y lo publica el heartbeat para que el portal
# muestre brokers, ingestas y reloj sin leer logs. Se pierde al reiniciar (correcto: refleja el proceso vivo).
RUNTIME: dict = {"brokers": {}, "ingest": {}, "clock_offset_ms": None, "started_at": _utc_now_iso()}


def runtime_set(section: str, key: str, value) -> None:
    RUNTIME.setdefault(section, {})[key] = value


_IP_STATE: dict = {"ip": None, "since": None, "checked_at": None}
_IP_CHECK_EVERY_S = 300  # 5 min


async def _track_public_ip(db) -> str | None:
    """Registra la IP pública de salida cada 5 min y alerta UNA vez por cambio.

    Permite medir cuánto dura cada IP del ISP (heartbeats.metrics->>'public_ip').
    """
    import aiohttp
    now = datetime.now(timezone.utc)
    last = _IP_STATE["checked_at"]
    if last is not None and (now - last).total_seconds() < _IP_CHECK_EVERY_S:
        return _IP_STATE["ip"]
    _IP_STATE["checked_at"] = now
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get("https://api.ipify.org",
                                   timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"ipify status {resp.status}")
                ip = (await resp.text()).strip()
        import ipaddress
        ipaddress.ip_address(ip)  # ValueError si no es una IP (página de error, HTML)
    except Exception as e:
        log.warning("public_ip_check_failed", error=str(e))
        return _IP_STATE["ip"]

    if _IP_STATE["ip"] is None and not _IP_STATE.get("seeded"):
        _IP_STATE["seeded"] = True
        try:
            rows = await db.select("heartbeats", ["metrics"], {"service": "engine"},
                                   order_by="-reported_at", limit=60)
            last_ip = next(((r.get("metrics") or {}).get("public_ip") for r in rows
                            if (r.get("metrics") or {}).get("public_ip")), None)
            if last_ip:
                _IP_STATE["ip"] = last_ip
        except Exception:
            pass
    prev, since = _IP_STATE["ip"], _IP_STATE["since"]
    if ip == prev and since is None:
        _IP_STATE["since"] = now  # sembrada desde heartbeats: empezamos a medir desde ahora
    if ip != prev:
        _IP_STATE["ip"], _IP_STATE["since"] = ip, now
        if prev is not None:
            lasted_h = round((now - since).total_seconds() / 3600, 2) if since else None  # None: cambió con el engine apagado
            log.warning("public_ip_changed", previous_ip=prev, current_ip=ip, lasted_hours=lasted_h)
            try:
                await db.insert("alerts", {
                    "level": "warn",
                    "category": "system",
                    "title": "IP pública cambió",
                    "message": f"{prev} → {ip} " + (f"(duró al menos {lasted_h} h). " if lasted_h is not None
                                                     else "(cambió con el engine apagado). ") +
                               "Si operás con la key de Binance, actualizá la IP autorizada.",
                    "metadata": {"previous_ip": prev, "current_ip": ip, "lasted_hours": lasted_h},
                })
            except Exception:
                pass
        else:
            log.info("public_ip_initial", current_ip=ip)
    return ip


async def heartbeat() -> None:
    from src.core.db import get_db
    db = get_db()
    ip = await _track_public_ip(db)
    await db.insert("heartbeats", {
        "service": "engine",
        "status": "healthy",
        "metrics": {**RUNTIME, "public_ip": ip},
    })


# ============================================================
# INGESTA DE MERCADO
# ============================================================

async def ingest_market_data() -> None:
    """
    Ingesta OHLCV routeada por asset_class:
    - crypto (default): CCXT/Binance
    - equities: Yahoo Finance
    """
    from src.data.market_crypto import CryptoMarketData
    from src.data.market_equities import EquitiesMarketData
    from src.core.db import get_db
    from src.core.config import DBConfig

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    # Agrupar universos por asset_class
    crypto_symbols = set()
    equities_symbols = set()
    timeframes_crypto = set()
    timeframes_equities = set()

    for pool_name in cfg.enabled_pools():
        pool_cfg = cfg.pool(pool_name)
        symbols = pool_cfg.get("universe", [])
        tf = pool_cfg.get("timeframe", "1h")
        additional_tfs = pool_cfg.get("additional_timeframes", [])
        asset_class = pool_cfg.get("asset_class", "crypto")
        all_tfs = {tf, *additional_tfs}
        if asset_class == "equities":
            equities_symbols.update(symbols)
            timeframes_equities.update(all_tfs)
        else:
            crypto_symbols.update(symbols)
            timeframes_crypto.update(all_tfs)

    # Crypto
    if crypto_symbols:
        md = CryptoMarketData()
        try:
            total = 0
            for tf in timeframes_crypto:
                total += await md.ingest_universe(sorted(crypto_symbols), timeframe=tf, limit=500)
            log.info("crypto_ingested", total=total, symbols=len(crypto_symbols), timeframes=list(timeframes_crypto))
            if total > 0:
                runtime_set("ingest", "binance", {"at": _utc_now_iso(), "rows": total, "symbols": len(crypto_symbols)})
            else:
                log.error("crypto_ingest_empty", symbols=len(crypto_symbols))
            record_clock_offset(md)
        finally:
            await md.close()

    # Equities
    if equities_symbols:
        md = EquitiesMarketData()
        try:
            total = 0
            for tf in timeframes_equities:
                total += await md.ingest_universe(sorted(equities_symbols), timeframe=tf, lookback_days=60)
            log.info("equities_ingested_total", total=total, symbols=len(equities_symbols), timeframes=list(timeframes_equities))
            runtime_set("ingest", "yahoo", {"at": _utc_now_iso(), "rows": total, "symbols": len(equities_symbols)})
        finally:
            await md.close()


async def ingest_news() -> None:
    log.info("ingest_news_skipped", reason="no news source configured")


# ============================================================
# FEATURES + SCORING
# ============================================================

async def compute_features_and_score() -> None:
    """
    Corre scoring para todos los pools habilitados, cada uno con su universo
    y su config.
    """
    from src.core.db import get_db
    from src.core.config import DBConfig

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    for pool_name in cfg.enabled_pools():
        await _score_pool(pool_name, cfg)


async def _score_pool(pool_name: str, cfg) -> None:
    """Scoring para un pool específico."""
    from src.core.db import get_db
    from src.features.technical import compute_technical_features
    from src.features.regime import detect_regime
    from src.scoring.components import compute_all_components
    from src.scoring.aggregator import aggregate
    from src.scoring.state_machine import transition
    from src.scoring.confidence import evaluate_high_confidence
    from src.risk.stops import LEVELS_VERSION, compute_stop_target, compute_rr_ratio
    from src.data.market_crypto import CryptoMarketData

    db = get_db()
    pool_cfg = cfg.pool(pool_name)
    universe = pool_cfg.get("universe", [])
    weights = pool_cfg.get("weights", {})
    thresholds = pool_cfg.get("thresholds", {})
    stops_cfg = pool_cfg.get("stops", {})
    confidence_cfg = cfg.confidence
    timeframe = pool_cfg.get("timeframe", "1h")

    if not universe:
        log.warning("pool_empty_universe", pool=pool_name)
        return

    # Régimen (compartido, usa BTC daily)
    btc_rows = await db.select(
        "ohlcv",
        filters={"symbol": "BTC/USDT", "timeframe": "1h"},
        order_by="-ts",
        limit=50 * 24,
    )
    btc_above_sma50 = False
    if len(btc_rows) >= 50:
        btc_df = pd.DataFrame(btc_rows)
        btc_df["close"] = pd.to_numeric(btc_df["close"])
        btc_df = btc_df.sort_values("ts")
        btc_daily = btc_df.iloc[::24].reset_index(drop=True)
        if len(btc_daily) >= 50:
            sma50 = btc_daily["close"].tail(50).mean()
            current = btc_daily["close"].iloc[-1]
            btc_above_sma50 = bool(current > sma50)

    regime_data = await detect_regime(btc_above_sma50=btc_above_sma50)

    # Spreads actuales (acciones: Yahoo; cripto: Binance)
    asset_class = pool_cfg.get("asset_class", "crypto")
    if asset_class == "equities":
        from src.data.market_equities import EquitiesMarketData
        md = EquitiesMarketData()
    else:
        md = CryptoMarketData()
    spreads: dict[str, float] = {}
    try:
        for sym in universe:
            try:
                spreads[sym] = await md.bid_ask_spread(sym)
            except Exception:
                spreads[sym] = 0.001
    finally:
        await md.close()

    scored_count = 0

    for symbol in universe:
        try:
            rows = await db.select(
                "ohlcv",
                filters={"symbol": symbol, "timeframe": timeframe},
                order_by="-ts",
                limit=500,
            )
            if len(rows) < 200:
                log.warning("insufficient_ohlcv", symbol=symbol, rows=len(rows), tf=timeframe)
                continue

            df = pd.DataFrame(rows)
            df["ts"] = pd.to_datetime(df["ts"])
            for col in ["open", "high", "low", "close", "volume"]:
                df[col] = pd.to_numeric(df[col])

            features = compute_technical_features(df)
            if not features:
                continue

            features["regime"] = regime_data["regime"]
            features["btc_dominance"] = regime_data["btc_dominance"]
            features["fear_greed"] = regime_data["fear_greed"]
            features["sentiment_score"] = 0.0
            features["news_count_7d"] = 0
            features["bid_ask_spread_pct"] = spreads.get(symbol, 0.001)
            features["volume_24h_usd"] = 500_000_000
            features["has_event_in_48h"] = False

            await db.upsert("features", {
                "symbol": symbol,
                "ts": _utc_now_iso(),
                "rsi": features.get("rsi"),
                "macd": features.get("macd"),
                "macd_signal": features.get("macd_signal"),
                "macd_hist": features.get("macd_hist"),
                "sma_20": features.get("sma_20"),
                "sma_50": features.get("sma_50"),
                "sma_200": features.get("sma_200"),
                "atr": features.get("atr"),
                "adx": features.get("adx"),
                "volume_ratio": features.get("volume_ratio"),
                "price_above_sma200": features.get("price_above_sma200"),
                "regime": features.get("regime"),
                "volatility_regime": features.get("volatility_regime"),
                "btc_dominance": features.get("btc_dominance"),
                "fear_greed": features.get("fear_greed"),
                "sentiment_score": features.get("sentiment_score"),
                "news_count_7d": features.get("news_count_7d"),
                "bid_ask_spread_pct": features.get("bid_ask_spread_pct"),
                "volume_24h_usd": features.get("volume_24h_usd"),
                "has_event_in_48h": features.get("has_event_in_48h"),
            }, on_conflict="symbol,ts")

            # Core pool uses contrarian sentiment (F&G low = buy opportunity)
            is_contrarian = pool_name == "core"
            components = compute_all_components(features, is_crypto=(asset_class == "crypto"), contrarian=is_contrarian)
            score_total = aggregate(components, weights)

            # Posición abierta en ESTE pool?
            pos_rows = await db.select("positions", filters={"symbol": symbol, "pool": pool_name})
            has_position = len(pos_rows) > 0

            state = transition(
                current_state="IGNORE",
                score=score_total,
                thresholds=thresholds,
                has_open_position=has_position,
            )

            # Stop/target y RR
            price = features.get("close", 0)
            atr = features.get("atr", 0)
            if atr > 0 and price > 0:
                stop, target = compute_stop_target(
                    price, atr,
                    stop_multiplier=stops_cfg.get("atr_stop_multiplier", 2.0),
                    target_multiplier=stops_cfg.get("atr_target_multiplier", 4.0),
                )
                rr = compute_rr_ratio(price, stop, target)
            else:
                stop, target, rr = 0, 0, 0

            recent = await db.select(
                "scores",
                ["score_total"],
                filters={"symbol": symbol, "pool": pool_name},
                order_by="-ts",
                limit=3,
            )
            score_history = [r["score_total"] for r in recent]

            # Tactical pool: no requerimos régimen risk_on para confidence
            regime_for_check = features.get("regime", "neutral")
            if not pool_cfg.get("require_risk_on_regime", True):
                regime_for_check = "risk_on"

            confidence_check = evaluate_high_confidence(
                score_total=score_total,
                score_technical=components.technical,
                indicators_aligned=components.indicators_aligned,
                price_above_sma200=features.get("price_above_sma200", False),
                volume_ratio=features.get("volume_ratio", 1),
                market_regime=regime_for_check,
                has_event_in_48h=features.get("has_event_in_48h", False),
                risk_reward_ratio=rr,
                score_history=score_history,
                bid_ask_spread_pct=features.get("bid_ask_spread_pct", 0.001),
                required_signals=confidence_cfg.get("required_signals", 3),
                sustained_periods=confidence_cfg.get("sustained_periods", 2),
            )

            await db.insert("scores", {
                "symbol": symbol,
                "ts": _utc_now_iso(),
                "score_total": score_total,
                "score_technical": components.technical,
                "score_fundamental": components.fundamental,
                "score_sentiment": components.sentiment,
                "score_risk": components.risk,
                "score_timing": components.timing,
                "state": state,
                "passes_high_confidence": confidence_check.passes,
                "confidence_checks": confidence_check.checks,
                "indicators_aligned": components.indicators_aligned,
                "pool": pool_name,
            })

            scored_count += 1
            log.info("scored", pool=pool_name, symbol=symbol, score=score_total, state=state)

            # Record prediction for tracking accuracy
            if state in ("WATCHLIST", "CANDIDATE", "AGGRESSIVE") and price > 0:
                try:
                    from src.predictions.recorder import record_prediction
                    bias = "bullish" if components.technical >= 60 else "bearish" if components.technical <= 40 else "neutral"
                    await record_prediction(
                        db, symbol=symbol, bias=bias, confidence=score_total,
                        price=price, source="scoring", source_id=None,
                        pool=pool_name,
                        expected_target=target if target > 0 else None,
                        expected_stop=stop if stop > 0 else None,
                        eval_window_hours=4,
                        context={
                            "rsi": features.get("rsi"),
                            "macd_hist": features.get("macd_hist"),
                            "adx": features.get("adx"),
                            "volume_ratio": features.get("volume_ratio"),
                            "regime": features.get("regime"),
                            "fear_greed": features.get("fear_greed"),
                            "price_above_sma200": features.get("price_above_sma200"),
                            "state": state,
                            "levels_version": LEVELS_VERSION,
                        },
                    )
                except Exception as e:
                    log.warning("prediction_record_skip", error=str(e))

        except Exception as e:
            log.error("scoring_failed", pool=pool_name, symbol=symbol, error=str(e), exc_info=True)

    log.info("pool_scored", pool=pool_name, count=scored_count, regime=regime_data["regime"])


# ============================================================
# DECISIONES
# ============================================================

async def _submit_entry(db, decision: dict, pool_name: str, mode: str, source: str) -> dict:
    """Registra una decisión de entrada. En 'live' la ejecuta; en sombra queda status='shadow' sin capital.

    Ver src/risk/entry_mode.py: las fuentes sin ventaja validada operan en sombra por defecto.
    """
    from src.risk.entry_mode import LIVE, shadow_note
    if mode == LIVE:
        inserted = await db.insert("decisions", {**decision, "status": "pending"})
        from src.execution.executor import execute_decision
        await execute_decision(inserted, pool_name)
        return inserted
    risks = list(decision.get("risks") or []) + [shadow_note(source)]
    inserted = await db.insert("decisions", {**decision, "status": "shadow", "risks": risks})
    log.info("shadow_entry_recorded", pool=pool_name, symbol=decision.get("symbol"), source=source,
             action=decision.get("action"))
    return inserted


async def _recent_entry_exists(db, symbol: str, pool_name: str, tag: str, hours: float = 4.0) -> bool:
    """¿Hay una decisión reciente (no fallida) de esta fuente para el símbolo/pool? Evita duplicar la sombra."""
    rows = await db.select("decisions", filters={"symbol": symbol, "pool": pool_name},
                           order_by="-created_at", limit=10)
    now = datetime.now(timezone.utc)
    for d in rows or []:
        if not (d.get("justification") or "").startswith(tag):
            continue
        if d.get("status") in ("failed", "blocked"):
            continue
        age_h = (now - pd.to_datetime(d["created_at"], utc=True)).total_seconds() / 3600
        if age_h < hours:
            return True
    return False


async def evaluate_decisions() -> None:
    from src.core.db import get_db
    from src.core.config import DBConfig
    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    for pool_name in cfg.enabled_pools():
        await _evaluate_pool(pool_name, cfg)


async def _evaluate_pool(pool_name: str, cfg) -> None:
    from src.core.db import get_db
    from src.risk.sizing import compute_position_size
    from src.risk.stops import compute_stop_target
    from src.portfolio.manager import PortfolioManager

    db = get_db()
    pool_cfg = cfg.pool(pool_name)
    universe = pool_cfg.get("universe", [])
    risk_limits = pool_cfg.get("risk_limits", {})
    stops_cfg = pool_cfg.get("stops", {})

    portfolio = PortfolioManager()
    equity = await portfolio.current_equity_pool(pool_name)
    if equity <= 0:
        log.warning("no_equity_for_pool", pool=pool_name)
        return

    # ── Anticipatory signals for the entire pool ──
    tf = pool_cfg.get("timeframe", "1h")
    asset_class = pool_cfg.get("asset_class", "crypto")
    btc_candles = None

    if asset_class == "crypto":
        try:
            btc_rows = await db.select("ohlcv", filters={"symbol": "BTC/USDT", "timeframe": tf},
                                        order_by="-ts", limit=200)
            if btc_rows and len(btc_rows) > 30:
                btc_candles = pd.DataFrame(btc_rows).sort_values("ts").reset_index(drop=True)
                for c in ("open", "high", "low", "close", "volume"):
                    if c in btc_candles.columns:
                        btc_candles[c] = pd.to_numeric(btc_candles[c])
        except Exception:
            pass

    for symbol in universe:
        try:
            scores = await db.select(
                "scores",
                filters={"symbol": symbol, "pool": pool_name},
                order_by="-ts",
                limit=1,
            )
            if not scores:
                continue
            score = scores[0]

            # Load features early for direction decision
            features = await db.select("features", filters={"symbol": symbol}, order_by="-ts", limit=1)
            feat = features[0] if features else None

            # Las señales de "anticipación" (squeeze, acumulación, divergencia) ya no suman al score ni
            # promueven a CANDIDATE: el estudio de anticipación (dic-2026) no les encontró valor predictivo.
            anticipation_boost = 0.0
            anticipation_detail = ""

            # Determine action based on market regime + score
            regime = feat.get("regime", "neutral") if feat else "neutral"
            fg = int(feat.get("fear_greed", 50)) if feat else 50
            rsi = float(feat.get("rsi", 50)) if feat else 50
            price_above_sma200 = feat.get("price_above_sma200", True) if feat else True

            # Anticipation can promote a symbol to CANDIDATE-like behavior
            # even if the score alone wouldn't qualify it
            effective_score = float(score["score_total"]) + anticipation_boost
            original_state = score["state"]

            # If anticipation boosted score significantly, treat as CANDIDATE
            if original_state not in ("CANDIDATE", "AGGRESSIVE") and anticipation_boost >= 15:
                log.info("anticipation_promotion", pool=pool_name, symbol=symbol,
                         original_state=original_state, boost=anticipation_boost,
                         effective_score=effective_score)
                score = {**score, "state": "CANDIDATE", "score_total": effective_score}

            # Decide direction: LONG in bull, SHORT in bear, skip in neutral
            if score["state"] == "CANDIDATE":
                if regime == "risk_off" and fg < 25 and not price_above_sma200:
                    # Bear market: SHORT opportunity
                    trade_action = "SELL"
                else:
                    trade_action = "BUY"
            elif score["state"] == "AGGRESSIVE" and regime == "risk_off" and rsi > 60:
                # Strong bearish setup: overbought in bear market → SHORT
                trade_action = "SELL"
            else:
                continue

            # Ya tenemos posición en este pool?
            existing = await db.select("positions", filters={"symbol": symbol, "pool": pool_name})
            if existing:
                continue

            # Compuerta de tendencia: sin longs nuevos con el activo bajo su media de 4h
            if trade_action == "BUY":
                trend = await _trend_gate_blocks(pool_cfg, symbol, asset_class)
                if trend is not None:
                    log.info("trend_gate_blocked", pool=pool_name, symbol=symbol, reason=trend.reason,
                             score=float(score["score_total"]))
                    continue

            # Decisión reciente?
            recent_decisions = await db.select(
                "decisions",
                filters={"symbol": symbol, "pool": pool_name},
                order_by="-created_at",
                limit=1,
            )
            if recent_decisions:
                last = recent_decisions[0]
                last_ts = pd.to_datetime(last["created_at"])
                hours_since = (datetime.now(timezone.utc) - last_ts).total_seconds() / 3600
                if hours_since < 4 and last["status"] in ("pending", "approved", "executed", "shadow"):
                    continue

            if not feat:
                continue
            atr = float(feat["atr"] or 0)

            tf = pool_cfg.get("timeframe", "1h")
            last_ohlcv = await db.select(
                "ohlcv",
                ["close"],
                filters={"symbol": symbol, "timeframe": tf},
                order_by="-ts",
                limit=1,
            )
            price = float(last_ohlcv[0]["close"]) if last_ohlcv else float(feat["sma_20"] or 0)
            if price <= 0 or atr <= 0:
                continue

            # FVG filter: buscar gaps sin llenar debajo del precio actual
            try:
                from src.patterns.detector import detect_fvg
                candles_for_fvg = await db.select(
                    "ohlcv",
                    filters={"symbol": symbol, "timeframe": tf},
                    order_by="-ts",
                    limit=50,
                )
                if candles_for_fvg and len(candles_for_fvg) >= 5:
                    import pandas as _pd
                    fvg_df = _pd.DataFrame(candles_for_fvg).sort_values("ts").reset_index(drop=True)
                    for c in ("open", "high", "low", "close", "volume"):
                        if c in fvg_df.columns:
                            fvg_df[c] = _pd.to_numeric(fvg_df[c])
                    fvgs = detect_fvg(fvg_df, min_gap_atr=0.3)
                    # Si hay un FVG bullish sin llenar justo debajo del precio (dentro de 1 ATR),
                    # el precio puede retroceder a llenarlo antes de continuar → no entrar
                    unfilled_below = [f for f in fvgs if f.kind == "bullish" and not f.filled
                                      and f.top <= price and (price - f.top) < atr]
                    if unfilled_below:
                        log.info("fvg_filter_skip", pool=pool_name, symbol=symbol,
                                 gap_top=unfilled_below[0].top, gap_bottom=unfilled_below[0].bottom)
                        continue
            except Exception as e:
                log.warning("fvg_filter_error", symbol=symbol, error=str(e))

            stop_mult = stops_cfg.get("atr_stop_multiplier", 2.0)
            target_mult = stops_cfg.get("atr_target_multiplier", 4.0)

            if trade_action == "SELL":
                # SHORT: stop ABOVE entry, target BELOW
                stop = price + atr * stop_mult
                target = price - atr * target_mult
            else:
                # LONG: stop BELOW entry, target ABOVE
                stop = price - atr * stop_mult
                target = price + atr * target_mult

            is_btc_eth = symbol in ("BTC/USDT", "ETH/USDT")
            cur_pos = await portfolio.current_position_pct_pool(symbol, pool_name)

            sizing = compute_position_size(
                equity_usd=equity,
                entry_price=price,
                stop_price=stop,
                target_price=target,
                is_btc_or_eth=is_btc_eth,
                current_position_pct=cur_pos,
                max_risk_per_trade_pct=risk_limits.get("max_risk_per_trade_pct", 0.01),
                max_position_pct=risk_limits.get("max_position_pct", 0.20),
                max_position_btc_eth_pct=risk_limits.get("max_position_btc_eth_pct", 0.30),
                min_position_size_usd=risk_limits.get("min_position_size_usd", 15),
                min_profit_to_commission_ratio=stops_cfg.get("min_profit_to_commission_ratio", 3.0),
            )

            if not sizing.is_viable:
                log.info("sizing_not_viable", pool=pool_name, symbol=symbol, reason=sizing.reason)
                continue

            open_count = len(await db.select("positions", filters={"pool": pool_name}))
            if open_count >= risk_limits.get("max_open_positions", 2):
                continue

            direction_label = "SHORT" if trade_action == "SELL" else "LONG"
            justification = (
                f"[{pool_name}] {direction_label} Score {score['score_total']:.1f} | "
                f"Tech {score['score_technical']:.1f} ({score['indicators_aligned']} aligned) | "
                f"Regime {regime} F&G {fg}"
            )
            if anticipation_boost > 0:
                justification += f" | {anticipation_detail}"

            decision = {
                "symbol": symbol,
                "action": trade_action,
                "score": effective_score if anticipation_boost > 0 else score["score_total"],
                "score_id": score["id"],
                "pool": pool_name,
                "justification": justification,
                "risks": [],
                "stop_price": stop,
                "target_price": target,
                "size_units": sizing.size_units,
                "notional_usd": sizing.notional_usd,
                "entry_price": price,
                "requires_confirmation": False,
            }

            from src.risk.entry_mode import score_entry_mode
            mode = score_entry_mode(pool_cfg)
            await _submit_entry(db, decision, pool_name, mode, "entrada por score")
            log.info("decision_created", pool=pool_name, symbol=symbol, score=score["score_total"],
                     notional=sizing.notional_usd, mode=mode)

        except Exception as e:
            log.error("decision_eval_failed", pool=pool_name, symbol=symbol, error=str(e), exc_info=True)


# ============================================================
# MONITOREO DE POSICIONES
# ============================================================

async def watch_positions() -> None:
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_crypto import CryptoMarketData
    from src.data.market_equities import EquitiesMarketData

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()
    positions = await db.select("positions")
    if not positions:
        return

    # Cache de providers por asset class
    crypto_md = CryptoMarketData()
    equities_md = EquitiesMarketData()

    # Mapeo pool → asset_class
    pool_class: dict[str, str] = {}
    for pname in cfg.enabled_pools():
        pool_class[pname] = cfg.pool(pname).get("asset_class", "crypto")

    try:
        for pos in positions:
            try:
                asset_class = pool_class.get(pos["pool"], "crypto")
                md = equities_md if asset_class == "equities" else crypto_md
                ticker = await md.fetch_ticker(pos["symbol"])
                current_price = float(ticker.get("last", 0))
                if current_price <= 0:
                    continue

                entry = float(pos["entry_price"])
                size = float(pos["size_units"])
                stop = float(pos["stop_price"])
                target = float(pos["target_price"])

                # Lado explícito de la posición (no deducirlo del stop: el trailing lo cruza)
                is_short = position_is_short(pos)
                if is_short:
                    pnl_usd = (entry - current_price) * size
                    pnl_pct = (entry - current_price) / entry
                else:
                    pnl_usd = (current_price - entry) * size
                    pnl_pct = (current_price - entry) / entry

                await db.update("positions", {
                    "current_price": current_price,
                    "unrealized_pnl_usd": pnl_usd,
                    "unrealized_pnl_pct": pnl_pct,
                }, {"symbol": pos["symbol"], "pool": pos["pool"]})

                # Acumulación de Core (E26): sin stop/target/TP parcial; solo sale por su regla semanal
                if pos.get("strategy") == "core_accum":
                    continue

                # ——————————————————————————————————————
                # TRAILING STOP + PARTIAL TAKE PROFIT
                # Handles both LONG and SHORT positions
                # ——————————————————————————————————————
                risk = abs(entry - stop)  # distancia original de riesgo (1R)
                exit_reason = None
                side_label = "SHORT" if is_short else "LONG"

                if is_short:
                    # SHORT: stop hit when price goes UP, target hit when price goes DOWN
                    if current_price >= stop:
                        exit_reason = "stop"
                    elif current_price <= target:
                        exit_reason = "target"
                    elif risk > 0 and entry - current_price >= risk * 2:
                        # Partial TP for shorts at +2R
                        partial_done = pos.get("partial_tp_done", False)
                        if not partial_done:
                            half_size = size * 0.5
                            partial_pnl = (entry - current_price) * half_size
                            commission = half_size * current_price * 0.001
                            commission += entry_commission_from_exit(commission, entry, current_price)
                            await db.insert("trades", {
                                "symbol": pos["symbol"], "side": "SHORT",
                                "size_units": half_size,
                                "entry_price": entry, "exit_price": current_price,
                                "entry_at": pos["opened_at"], "exit_at": _utc_now_iso(),
                                "pnl_usd": partial_pnl - commission,
                                "pnl_pct": (entry - current_price) / entry,
                                "commission_usd": commission,
                                "exit_reason": "partial_tp",
                                "pool": pos["pool"], "hold_hours": 0,
                                "strategy_name": "trailing",
                            })
                            await db.update("positions", {
                                "size_units": size - half_size,
                                "stop_price": entry,  # trailing: stop → breakeven
                                "partial_tp_done": True,
                            }, {"symbol": pos["symbol"], "pool": pos["pool"]})
                            log.info("partial_tp_short", symbol=pos["symbol"],
                                     pnl=round(partial_pnl, 2), new_stop=entry)
                            await db.insert("alerts", {
                                "level": "info", "category": "position",
                                "title": f"Partial TP SHORT {pos['symbol']} +{((entry-current_price)/entry*100):.1f}%",
                                "message": f"Cerró 50% short en ${current_price:.2f}. Stop → breakeven ${entry:.2f}",
                                "metadata": {"symbol": pos["symbol"], "pool": pos["pool"]},
                            })
                else:
                    # LONG: original logic
                    if current_price <= stop:
                        exit_reason = "stop"
                    elif current_price >= target:
                        exit_reason = "target"
                    elif risk > 0 and current_price >= entry + risk * 2:
                        partial_done = pos.get("partial_tp_done", False)
                        if not partial_done:
                            half_size = size * 0.5
                            # Vender la mitad en el broker (paper: simulado; Alpaca/Binance: orden real)
                            from src.execution.executor import execute_sell
                            fill = await execute_sell({**pos, "size_units": half_size}, current_price, "partial_tp", pos["pool"])
                            if fill is None:
                                log.warning("partial_tp_not_filled", symbol=pos["symbol"])
                                continue
                            current_price = float(fill.get("avg_fill_price") or current_price)
                            partial_pnl = (current_price - entry) * half_size
                            commission = float(fill.get("commission") or 0)
                            commission += entry_commission_from_exit(commission, entry, current_price)
                            await db.insert("trades", {
                                "symbol": pos["symbol"], "side": "LONG",
                                "size_units": half_size,
                                "entry_price": entry, "exit_price": current_price,
                                "entry_at": pos["opened_at"], "exit_at": _utc_now_iso(),
                                "pnl_usd": partial_pnl - commission,
                                "pnl_pct": (current_price - entry) / entry,
                                "commission_usd": commission,
                                "exit_reason": "partial_tp",
                                "pool": pos["pool"], "hold_hours": 0,
                                "strategy_name": "trailing",
                            })
                            await db.update("positions", {
                                "size_units": size - half_size,
                                "stop_price": entry,  # trailing: stop → breakeven
                                "partial_tp_done": True,
                            }, {"symbol": pos["symbol"], "pool": pos["pool"]})
                            log.info("partial_tp_executed", symbol=pos["symbol"],
                                     pnl=round(partial_pnl, 2), new_stop=entry)
                            await db.insert("alerts", {
                                "level": "info", "category": "position",
                                "title": f"Partial TP {pos['symbol']} +{((current_price-entry)/entry*100):.1f}%",
                                "message": f"Cerró 50% en ${current_price:.2f}. Stop → breakeven ${entry:.2f}",
                                "metadata": {"symbol": pos["symbol"], "pool": pos["pool"]},
                            })

                # 4. Trailing stop: si ya hizo partial, mover stop con el precio
                if not exit_reason and risk > 0 and pos.get("partial_tp_done"):
                    if is_short:
                        # SHORT trailing: move stop DOWN as price drops
                        new_stop = current_price + risk
                        if new_stop < stop:
                            await db.update("positions", {"stop_price": new_stop},
                                {"symbol": pos["symbol"], "pool": pos["pool"]})
                            log.debug("trailing_stop_short", symbol=pos["symbol"],
                                      old_stop=stop, new_stop=new_stop)
                    else:
                        # LONG trailing: move stop UP as price rises
                        new_stop = current_price - risk
                        if new_stop > stop:
                            await db.update("positions", {"stop_price": new_stop},
                                {"symbol": pos["symbol"], "pool": pos["pool"]})
                            log.debug("trailing_stop_moved", symbol=pos["symbol"],
                                      old_stop=stop, new_stop=new_stop)

                # Salida por tiempo (estrategias con plazo, p. ej. rebote tras capitulación)
                if not exit_reason and pos.get("max_hold_until"):
                    if datetime.now(timezone.utc) >= pd.to_datetime(pos["max_hold_until"], utc=True):
                        exit_reason = "time_exit"

                if exit_reason:
                    await _close_paper_position(pos, current_price, exit_reason)

            except Exception as e:
                log.error("watch_position_failed", symbol=pos.get("symbol"), error=str(e))
    finally:
        await crypto_md.close()
        await equities_md.close()


async def process_close_requests() -> None:
    """Cada 30 s. Cierres manuales pedidos desde el portal (position_close_requests): vende por el
    broker con el mismo camino que stop/target y deja el resultado en el pedido."""
    from src.core.db import get_db
    from src.data.market_crypto import CryptoMarketData
    from src.data.market_equities import EquitiesMarketData, is_equity_symbol
    db = get_db()
    pending = await db.select("position_close_requests", filters={"status": "pending"}, order_by="requested_at", limit=10)
    if not pending:
        return
    crypto_md, equities_md = None, None
    try:
        for req in pending:
            rid = req["id"]
            await db.update("position_close_requests", {"status": "processing"}, {"id": rid})
            try:
                pos_rows = await db.select("positions", filters={"id": req["position_id"]}, limit=1)
                if not pos_rows:
                    await db.update("position_close_requests", {"status": "not_found", "processed_at": _utc_now_iso(),
                                                                "error": "la posición ya no existe"}, {"id": rid})
                    continue
                pos = pos_rows[0]
                if is_equity_symbol(pos["symbol"]):
                    equities_md = equities_md or EquitiesMarketData()
                    md = equities_md
                else:
                    crypto_md = crypto_md or CryptoMarketData()
                    md = crypto_md
                ticker = await md.fetch_ticker(pos["symbol"])
                price = float(ticker.get("last") or pos.get("current_price") or pos["entry_price"])
                await _close_paper_position(pos, price, "manual")
                still_open = await db.select("positions", filters={"id": req["position_id"]}, limit=1)
                if still_open:
                    await db.update("position_close_requests", {
                        "status": "failed", "processed_at": _utc_now_iso(),
                        "error": "el broker no llenó la venta (mercado cerrado o rechazo); la posición sigue abierta",
                    }, {"id": rid})
                    continue
                trade = await db.select("trades", filters={"symbol": pos["symbol"], "pool": pos["pool"]}, order_by="-exit_at", limit=1)
                t = trade[0] if trade else {}
                await db.update("position_close_requests", {
                    "status": "done", "processed_at": _utc_now_iso(),
                    "exit_price": t.get("exit_price", price), "pnl_usd": t.get("pnl_usd"),
                }, {"id": rid})
                log.info("close_request_done", symbol=pos["symbol"], pool=pos["pool"], pnl=t.get("pnl_usd"))
            except Exception as e:
                log.error("close_request_failed", id=rid, error=str(e), exc_info=True)
                await db.update("position_close_requests", {"status": "failed", "processed_at": _utc_now_iso(),
                                                            "error": str(e)[:300]}, {"id": rid})
    finally:
        for md in (crypto_md, equities_md):
            if md is not None:
                await md.close()


async def _close_paper_position(position: dict, exit_price: float, reason: str) -> None:
    """Cierra la posición: vende en el broker (paper simula) y registra el trade. Si el broker no
    llena la venta, la posición queda abierta y se reintenta en la próxima vuelta."""
    from src.core.db import get_db
    from src.execution.executor import execute_sell
    db = get_db()

    symbol = position["symbol"]
    pool_name = position["pool"]
    entry = float(position["entry_price"])
    size = float(position["size_units"])
    opened_at = position["opened_at"]
    stop = float(position.get("stop_price") or 0)
    target = float(position.get("target_price") or 0)

    fill = await execute_sell(position, exit_price, reason, pool_name)
    if fill is None:
        log.warning("close_position_not_filled", symbol=symbol, pool=pool_name, reason=reason)
        return
    exit_price = float(fill.get("avg_fill_price") or exit_price)
    commission = float(fill.get("commission") or 0)
    # La comisión de entrada solo vive en orders.commission_paid: se suma al ledger (ambas puntas)
    commission += entry_commission_from_exit(commission, entry, exit_price)

    # Lado explícito de la posición (no deducirlo del stop: el trailing lo cruza)
    is_short = position_is_short(position)
    if is_short:
        pnl_usd = (entry - exit_price) * size
        pnl_pct = (entry - exit_price) / entry
    else:
        pnl_usd = (exit_price - entry) * size
        pnl_pct = (exit_price - entry) / entry

    opened_dt = pd.to_datetime(opened_at)
    hold_hours = (datetime.now(timezone.utc) - opened_dt).total_seconds() / 3600

    # Qué strategy generó esta posición (via la decision)
    strategy_name = "score_based"
    orders = await db.select("orders", filters={"symbol": symbol, "pool": pool_name}, order_by="-created_at", limit=1)
    if orders and orders[0].get("decision_id"):
        decisions = await db.select("decisions", filters={"id": orders[0]["decision_id"]}, limit=1)
        if decisions:
            just = (decisions[0].get("justification") or "").lower()
            # Extraer strategy name del justification (format: "[strategy_name] ...")
            if just.startswith("["):
                end = just.find("]")
                if end > 1:
                    strategy_name = just[1:end]

    await db.insert("trades", {
        "symbol": symbol,
        "side": "SHORT" if is_short else "LONG",
        "size_units": size,
        "entry_price": entry,
        "exit_price": exit_price,
        "entry_at": opened_at,
        "exit_at": _utc_now_iso(),
        "pnl_usd": pnl_usd - commission,
        "pnl_pct": pnl_pct,
        "commission_usd": commission,
        "exit_reason": reason,
        "hold_hours": hold_hours,
        "score_at_entry": position.get("score_at_entry"),
        "score_at_exit": position.get("current_score"),
        "pool": pool_name,
        "strategy_name": strategy_name,
    })

    await db.delete("positions", {"symbol": symbol, "pool": pool_name})

    await db.insert("alerts", {
        "level": "info",
        "category": "trade",
        "title": f"[{pool_name}] {symbol} {reason.upper()}",
        "message": f"PnL: ${pnl_usd:.2f} ({pnl_pct*100:.2f}%) · hold {hold_hours:.1f}h",
        "metadata": {"symbol": symbol, "pool": pool_name, "reason": reason, "pnl_usd": pnl_usd},
    })

    # ── Post-trade analysis (auto-learning) ──
    try:
        from src.learning.trade_analyzer import analyze_trade
        trade_data = {
            "symbol": symbol, "pool": pool_name,
            "entry_price": entry, "exit_price": exit_price,
            "pnl_usd": pnl_usd, "pnl_pct": pnl_pct,
            "exit_reason": reason, "opened_at": opened_at,
            "closed_at": _utc_now_iso(), "stop_price": stop,
            "target_price": target, "high_water": position.get("high_water", entry),
            "entry_reason": strategy_name, "breakeven_moved": position.get("partial_tp_done", False),
        }
        await analyze_trade(db, trade_data)
    except Exception as e:
        log.debug("post_trade_analysis_skip", error=str(e))

    log.info("position_closed", pool=pool_name, symbol=symbol, reason=reason, pnl_usd=pnl_usd)


async def watch_candidates() -> None:
    from src.core.db import get_db
    db = get_db()
    scores = await db.select("scores", filters={"state": "CANDIDATE"}, order_by="-ts", limit=20)
    log.info("watch_candidates", count=len(scores))


# ============================================================
# ÓRDENES
# ============================================================

async def reconcile_orders() -> None:
    from src.core.db import get_db
    db = get_db()
    pending = await db.select("orders", filters={"state": "SUBMITTED"})
    log.info("reconcile_orders", pending=len(pending))


# ============================================================
# EQUITY SNAPSHOTS (por pool)
# ============================================================

async def snapshot_equity() -> None:
    from src.core.db import get_db
    from src.core.config import DBConfig
    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    # Include all pools that have capital events (scalper has its own config key)
    pools = set(cfg.enabled_pools())
    # Always include scalper — it has trades and capital but no pools.scalper config
    pools.add("scalper")
    # Savings siempre: recibe transferencias aunque la lectura de capital_events falle o se trunque
    pools.add("savings")
    # Also include any pool that has capital events
    try:
        cap_pools = await db.select("capital_events", ["pool"])
        for cp in cap_pools:
            if cp.get("pool"):
                pools.add(cp["pool"])
    except Exception:
        pass

    equities: dict[str, float] = {}
    for pool_name in pools:
        equities[pool_name] = await _snapshot_pool(pool_name)

    # Corte por drawdown consolidado (risk.drawdown.total_kill_pct). Solo con TODOS los pools snapshoteados.
    try:
        from src.risk.drawdown_guard import run_guard
        await run_guard(db, equities)
    except Exception as e:
        log.error("drawdown_guard_failed", error=str(e), exc_info=True)


HWM_FLOW_KEY = "accounting.hwm_flow_adjusted_v1"


async def run_savings_reconcile() -> None:
    """Cada 1 min. ÚNICO lugar que crea transferencias a Savings (40 % de cada ganancia neta)."""
    try:
        from src.core.db import get_db
        from src.portfolio.savings import reconcile_savings
        await reconcile_savings(get_db())
    except Exception as e:
        log.error("savings_reconcile_failed", error=str(e), exc_info=True)


async def _rebaseline_hwm(db, pool_name: str) -> Optional[tuple[float, dict]]:
    """Una sola vez por pool: calcula el HWM descontando los flujos de capital. NO marca el pool como
    hecho (eso lo hace _mark_rebaselined tras insertar el snapshot). None si ya estaba hecho o falló."""
    from src.portfolio.savings import fetch_all, replay_hwm
    try:
        rows = await db.select("config", ["value"], {"key": HWM_FLOW_KEY})
        done = dict(rows[0]["value"]) if rows and isinstance(rows[0].get("value"), dict) else {}
        if pool_name in done:
            return None
        snaps = await fetch_all(db, "equity_snapshots", "id,ts,total_equity_usd", order="id",
                                eq=("pool", pool_name))
        evs = await fetch_all(db, "capital_events", "id,event_type,amount_usd,performed_at", order="id",
                              eq=("pool", pool_name))
        hwm = replay_hwm(
            [(r["ts"], float(r["total_equity_usd"])) for r in snaps],
            [(e["performed_at"], float(e["amount_usd"]) * (1 if e["event_type"] == "deposit" else -1))
             for e in evs],
        )
        done[pool_name] = _utc_now_iso()
        return hwm, done
    except Exception as e:
        log.warning("hwm_rebaseline_failed", pool=pool_name, error=str(e))
        return None


async def _mark_rebaselined(db, pool_name: str, done: dict, hwm: float) -> None:
    """Marca el pool como re-baselineado. Solo se llama tras insertar con éxito el snapshot."""
    try:
        await db.upsert("config", {"key": HWM_FLOW_KEY, "value": done, "category": "accounting",
                                   "description": "Pools con HWM re-baselineado descontando flujos de capital"},
                        on_conflict="key")
        log.info("hwm_rebaselined", pool=pool_name, hwm=round(hwm, 4))
    except Exception as e:
        log.warning("hwm_rebaseline_mark_failed", pool=pool_name, error=str(e))


def position_value(p: dict) -> float:
    """Valor de la posición para la equity. cash ya descontó size × entry, así que un SHORT vale
    size × entry + (entry − actual) × size (antes se valuaba como LONG: un short ganador restaba equity).
    Lado: positions.side (respaldo: stop sobre la entrada si no hay lado)."""
    size = float(p["size_units"])
    entry = float(p["entry_price"])
    current = float(p.get("current_price") or entry)
    is_short = position_is_short(p)
    return size * (2 * entry - current) if is_short else size * current


async def _snapshot_pool(pool_name: str) -> float:
    from src.core.db import get_db
    from src.portfolio.savings import adjusted_hwm, flow_adjusted_daily_pnl, fetch_all
    db = get_db()

    last = await db.select("equity_snapshots", filters={"pool": pool_name}, order_by="-ts", limit=1)
    prev_equity = float(last[0]["total_equity_usd"]) if last else 0.0
    hwm = float(last[0]["high_water_mark"]) if last else 0.0

    # Paginado: PostgREST corta en 1000 filas y Savings acumula una fila por transferencia
    cap_events = await fetch_all(db, "capital_events", "id,amount_usd,event_type,performed_at",
                                 eq=("pool", pool_name))
    total_deposited = sum(
        float(e["amount_usd"]) * (1 if e["event_type"] == "deposit" else -1)
        for e in cap_events
    )
    # Flujo neto de capital desde el último snapshot: no es ganancia ni pérdida
    net_flow = 0.0
    if last:
        last_ts = pd.to_datetime(last[0]["ts"], utc=True)
        for e in cap_events:
            if e.get("performed_at") and pd.to_datetime(e["performed_at"], utc=True) > last_ts:
                net_flow += float(e["amount_usd"]) * (1 if e["event_type"] == "deposit" else -1)

    positions = await db.select("positions", filters={"pool": pool_name})
    positions_value = 0.0
    unrealized = 0.0
    for p in positions:
        positions_value += position_value(p)
        unrealized += float(p.get("unrealized_pnl_usd") or 0)

    trades = await fetch_all(db, "trades", "id,pnl_usd", eq=("pool", pool_name))
    realized = sum(float(t["pnl_usd"]) for t in trades)

    cost_basis = sum(
        float(p["size_units"]) * float(p["entry_price"])
        for p in positions
    )
    cash = total_deposited + realized - cost_basis

    total_equity = cash + positions_value
    rb = await _rebaseline_hwm(db, pool_name)
    rebased = rb[0] if rb else None
    if rebased is not None:
        new_hwm = max(rebased, total_equity) if rebased > 0 else total_equity
    else:
        new_hwm = adjusted_hwm(hwm, net_flow, total_equity)
    dd = (new_hwm - total_equity) / new_hwm if new_hwm > 0 else 0
    daily_pnl = flow_adjusted_daily_pnl(total_equity, prev_equity, net_flow)

    await db.insert("equity_snapshots", {
        "ts": _utc_now_iso(),
        "total_equity_usd": total_equity,
        "cash_usd": cash,
        "positions_value_usd": positions_value,
        "unrealized_pnl_usd": unrealized,
        "daily_pnl_usd": daily_pnl,
        "daily_pnl_pct": daily_pnl / prev_equity if prev_equity > 0 else 0,
        "drawdown_from_hwm_pct": dd,
        "high_water_mark": new_hwm,
        "pool": pool_name,
    })
    if rb:
        await _mark_rebaselined(db, pool_name, rb[1], rb[0])

    log.info("equity_snapshot", pool=pool_name, total=round(total_equity, 2), cash=round(cash, 2), dd=round(dd * 100, 2))
    return total_equity


# ============================================================
# SCALPER (sesiones manuales + detector de oportunidades)
# ============================================================

async def run_scalper_tick() -> None:
    """Cada 15 s. No hace nada (1 query) si no hay sesión requested/active."""
    try:
        from src.scalper.runtime import run_tick
        await run_tick()
    except Exception as e:
        log.error("scalper_tick_failed", error=str(e), exc_info=True)


async def detect_scalper_opportunities() -> None:
    """Cada 3 min. Actualiza el radar y alerta si un símbolo está scalpeable."""
    try:
        from src.scalper.runtime import run_scan
        await run_scan()
    except Exception as e:
        log.error("scalper_scan_job_failed", error=str(e), exc_info=True)


async def check_brokers() -> None:
    """Al arrancar: conecta con el broker de cada mercado, loguea el modo y el saldo, y avisa si falla."""
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.execution.factory import get_broker, current_mode, CRYPTO, EQUITIES
    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()
    for ac in (CRYPTO, EQUITIES):
        try:
            broker = await get_broker(cfg, asset_class=ac, force_new=True)
            mode = current_mode(ac)
            bal = await broker.get_balance() if mode != "paper" else {"cash_usd": None}
            # Log summary instead of full holdings dict — Binance testnet has ~300
            # coins with Chinese names that crash Windows cp1252 console encoding.
            holdings = bal.get("holdings") or {}
            log.info("broker_ready", asset_class=ac, mode=mode, cash_usd=bal.get("cash_usd"),
                     holdings_count=len(holdings), account_status=bal.get("account_status"))
            runtime_set("brokers", ac, {"mode": mode, "ok": True, "cash_usd": bal.get("cash_usd"),
                                        "account_status": bal.get("account_status"), "at": _utc_now_iso()})
        except Exception as e:
            log.error("broker_check_failed", asset_class=ac, error=str(e))
            runtime_set("brokers", ac, {"mode": current_mode(ac), "ok": False, "error": str(e)[:160], "at": _utc_now_iso()})
            try:
                await db.insert("alerts", {
                    "level": "error", "category": "system",
                    "title": f"[broker] No se pudo conectar el broker de {ac}",
                    "message": str(e)[:300],
                    "metadata": {"asset_class": ac},
                })
            except Exception:
                pass


async def run_capitulation_bounce() -> None:
    """Rebote tras capitulación: compra tras caídas de 24h de 3 desvíos o más, sale a las 72h."""
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_crypto import CryptoMarketData
    from src.strategies import capitulation_bounce
    md = CryptoMarketData()
    try:
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        await capitulation_bounce.run(db, md, cfg.get("strategies.bounce", {}) or {}, now=market_now())
    except Exception as e:
        log.error("capitulation_bounce_failed", error=str(e), exc_info=True)
    finally:
        await md.close()


async def run_core_accum() -> None:
    """Cada hora: acumulación escalonada de Core (E26). Actúa una vez por vela semanal cerrada."""
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_crypto import CryptoMarketData
    from src.strategies import core_accum
    md = CryptoMarketData()
    try:
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        await core_accum.run(db, md, cfg.get("strategies.core_accum", {}) or {})
    except Exception as e:
        log.error("core_accum_job_failed", error=str(e), exc_info=True)
    finally:
        await md.close()


async def run_equities_intraday() -> None:
    """Cada 5 min en horario NYSE: velas 5m (Alpaca) → ORB apertura / Silver Bullet → decisión."""
    try:
        from src.orchestrator.equities_intraday import run
        await run()
    except Exception as e:
        log.error("equities_intraday_failed", error=str(e), exc_info=True)


async def run_horizon_forecast() -> None:
    """Cada hora (y al arrancar); registra una vez por día UTC. Pronóstico de 7/30/90/365 días por activo, registrado en predictions."""
    try:
        from src.forecast.horizon_job import run
        n = await run()
        if n:
            log.info("horizon_forecast_done", predictions=n)
    except Exception as e:
        log.error("horizon_forecast_job_failed", error=str(e), exc_info=True)


async def run_daily_history() -> None:
    """Diario 00:50 UTC (y un arranque diferido). Actualiza el diario de Yahoo en data/daily y corre una sola vez
    el backtest económico de pivotes (desarrollo). El holdout nunca se dispara desde acá."""
    try:
        from src.research.daily_history import refresh_and_maybe_backtest
        await refresh_and_maybe_backtest()
    except Exception as e:
        log.error("daily_history_job_failed", error=str(e), exc_info=True)


async def run_e13_dev() -> None:
    """Arranque diferido. Corre una sola vez el backtest de desarrollo preregistrado E13 si no existe data/e13_dev.json."""
    try:
        from src.research.e13_dev import run_once_if_due
        await run_once_if_due()
    except Exception as e:
        log.error("e13_dev_job_failed", error=str(e), exc_info=True)


async def run_postmortem_sweep_job() -> None:
    """Cada 30 min. Genera el postmortem de todo trade cerrado (todas las verticales) que aún no lo tenga."""
    try:
        from src.core.db import get_db
        from src.learning.postmortem_sweep import run_postmortem_sweep
        counts = await run_postmortem_sweep(get_db(), lookback_days=3, max_per_run=20, wait_for_lock=False)
        log.info("postmortem_sweep_done", **counts)
    except Exception as e:
        log.error("postmortem_sweep_failed", error=str(e), exc_info=True)


async def run_postmortem_backfill_job() -> None:
    """Una vez tras el arranque: barrido histórico completo para rellenar postmortems faltantes."""
    try:
        from src.core.db import get_db
        from src.learning.postmortem_sweep import run_postmortem_sweep
        counts = await run_postmortem_sweep(get_db(), lookback_days=None, max_per_run=200)
        log.info("postmortem_backfill_done", **counts)
    except Exception as e:
        log.error("postmortem_backfill_failed", error=str(e), exc_info=True)


async def run_trigger_monitor() -> None:
    """Cada 1 min. Verifica pattern triggers en 'watching' y ejecuta si se confirman."""
    try:
        from src.patterns.trigger_monitor import run_trigger_monitor
        await run_trigger_monitor()
    except Exception as e:
        log.error("trigger_monitor_failed", error=str(e), exc_info=True)


async def run_auto_analyzer() -> None:
    """Cada 15 min. Analiza patrones en todos los símbolos y crea triggers automáticos."""
    try:
        from src.patterns.auto_analyzer import run_auto_analyzer
        await run_auto_analyzer()
    except Exception as e:
        log.error("auto_analyzer_failed", error=str(e), exc_info=True)


async def run_candle_watcher() -> None:
    """Cada cierre de vela (~hora). Escanea patrones de price action en todos los símbolos."""
    try:
        from src.patterns.candle_watcher import run_candle_watcher
        await run_candle_watcher()
    except Exception as e:
        log.error("candle_watcher_failed", error=str(e), exc_info=True)


async def run_candle_shadow() -> None:
    """Cada 5 min (+40 s). Registrador prospectivo E12: patrones de velas 5m/15m en sombra (solo escribe señales)."""
    try:
        from src.research.candle_shadow import record_signals
        n = await record_signals()
        if n:
            log.info("candle_shadow_recorded", signals=n)
    except Exception as e:
        log.error("candle_shadow_failed", error=str(e), exc_info=True)


async def run_scalper_lab_record() -> None:
    """Cada minuto (+20 s). Laboratorio 1m en sombra del scalper: registra señales crudas (solo escribe señales).
    Independiente de auto_start; se apaga con scalper.config -> lab.enabled = false."""
    try:
        from src.scalper.lab import record_signals
        n = await record_signals()
        if n:
            log.info("scalper_lab_recorded", signals=n)
    except Exception as e:
        log.error("scalper_lab_record_failed", error=str(e), exc_info=True)


def sandbox_status(res: dict) -> dict:
    """Resumen del último ciclo del sandbox para heartbeats.metrics (observabilidad: sin esto, "sin operaciones" y
    "fallando" se ven igual desde la base)."""
    return {"at": _utc_now_iso(), "ok": True, "skipped": res.get("skipped"), "opened": res.get("opened", 0),
            "closed": res.get("closed", 0),
            "books": {k: {"equity": v.get("equity"), "blocked": v.get("blocked")}
                      for k, v in (res.get("books") or {}).items()}}


def record_clock_offset(md) -> None:
    """Guarda el desfase del reloj solo si la sincronización con Binance salió bien. ccxt arranca con timeDifference 0:
    sin este control, un corte de red durante la ingesta borraría una medición válida."""
    if getattr(md, "_time_synced", False):
        RUNTIME["clock_offset_ms"] = getattr(md.exchange, "options", {}).get("timeDifference")


def market_now() -> datetime:
    """Hora UTC para decidir si una vela ya cerró. Si el reloj de la máquina adelanta respecto de Binance
    (clock_offset_ms = local − servidor, medido en cada ingesta), se descuenta el adelanto: sin esto, con más de 30 s de
    adelanto los libros del sandbox tomarían una vela en curso como cerrada (look-ahead). Si atrasa o no hay medición, se
    usa la hora local: una vela se vería cerrada más tarde, nunca antes."""
    off = RUNTIME.get("clock_offset_ms")
    ahead = max(0.0, float(off)) if isinstance(off, (int, float)) and not isinstance(off, bool) else 0.0
    return datetime.now(timezone.utc) - timedelta(milliseconds=ahead)


async def run_sandbox_book() -> None:
    """Cada 5 min (+30 s). Sandbox de perps E27 con capital virtual: solo escribe en sandbox_trades.
    Se apaga con config sandbox.book -> enabled = false (en caliente)."""
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_crypto import CryptoMarketData
    from src.sandbox import book
    md = None
    try:
        md = CryptoMarketData()
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        res = await book.run(db, md, cfg.get(book.CONFIG_KEY, {}) or {}, now=market_now())
        RUNTIME["sandbox"] = sandbox_status(res)
        if res.get("opened") or res.get("closed"):
            log.info("sandbox_book", **res)
    except Exception as e:
        RUNTIME["sandbox"] = {"at": _utc_now_iso(), "ok": False, "error": str(e)[:200]}
        log.error("sandbox_book_failed", error=str(e), exc_info=True)
    finally:
        if md is not None:
            await md.close()


async def run_sandbox_discretionary() -> None:
    """Cada 5 min (+45 s). Libro discrecional de IA (D1): resuelve con código las decisiones que Claude registró en
    predictions (source discretionary_claude) y guarda velas 1d/1w una vez por día. Capital virtual; solo escribe en
    sandbox_trades y ohlcv. Se apaga con config sandbox.discretionary -> enabled = false (en caliente)."""
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_crypto import CryptoMarketData
    from src.sandbox import discretionary
    md = None
    try:
        md = CryptoMarketData()
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        res = await discretionary.run(db, md, cfg.get(discretionary.CONFIG_KEY, {}) or {}, now=market_now())
        RUNTIME["sandbox_discretionary"] = {"at": _utc_now_iso(), "ok": True, **res}
        if res.get("created") or res.get("closed") or res.get("rejected"):
            log.info("sandbox_discretionary", **res)
    except Exception as e:
        RUNTIME["sandbox_discretionary"] = {"at": _utc_now_iso(), "ok": False, "error": str(e)[:200]}
        log.error("sandbox_discretionary_failed", error=str(e), exc_info=True)
    finally:
        if md is not None:
            await md.close()


async def run_e13_shadow() -> None:
    """Cada hora (minuto :04). Sombra prospectiva E13-S (preregistro engine/docs/prereg-e13s-sombra-prospectiva-20261213.md):
    solo escribe en e13_shadow_events y alerts. Se apaga con config e13_shadow -> enabled = false (en caliente)."""
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_crypto import CryptoMarketData
    from src.research import e13_shadow
    md = None
    try:
        md = CryptoMarketData()
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        res = await e13_shadow.run(db, md, cfg.get(e13_shadow.CONFIG_KEY, {}) or {})
        if res.get("inserted") or res.get("updated") or res.get("closed"):
            log.info("e13_shadow", **{k: v for k, v in res.items() if k != "symbols"})
    except Exception as e:
        log.error("e13_shadow_failed", error=str(e) or type(e).__name__, exc_info=True)
    finally:
        if md is not None:
            await md.close()


async def run_event_scanner() -> None:
    """Cada 5 min (+45 s). Escáner de eventos E31 en sombra: solo escribe en event_shadow_signals y engine/data/.
    Se apaga con config event_scanner -> enabled = false (en caliente). Con tope de tiempo: nunca bloquea al orquestador."""
    import asyncio
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.research import event_scanner
    try:
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        res = await asyncio.wait_for(
            event_scanner.run(db, event_scanner.Http(), cfg.get(event_scanner.CONFIG_KEY, {}) or {}, now=market_now()), timeout=240)
        if res.get("events") or res.get("resolved") or res.get("backoff"):
            log.info("event_scanner", **res)
    except Exception as e:
        log.error("event_scanner_failed", error=str(e) or type(e).__name__, exc_info=True)


async def run_event_scanner_report() -> None:
    """Diario 00:55 UTC. Resumen E31 por familia × lado × horizonte en alerts (category research)."""
    import asyncio
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.research import event_scanner
    try:
        db = get_db()
        cfg = DBConfig(db)
        await cfg.refresh()
        await asyncio.wait_for(event_scanner.daily_report(db, cfg.get(event_scanner.CONFIG_KEY, {}) or {}), timeout=60)
    except Exception as e:
        log.error("event_scanner_report_failed", error=str(e) or type(e).__name__, exc_info=True)


async def run_scalper_lab_resolve() -> None:
    """Cada 5 min (+50 s). Laboratorio 1m: resuelve señales con >= 65 min (retornos, MFE/MAE, salidas simuladas)."""
    try:
        from src.scalper.lab import resolve_signals
        n = await resolve_signals()
        if n:
            log.info("scalper_lab_resolved", signals=n)
    except Exception as e:
        log.error("scalper_lab_resolve_failed", error=str(e), exc_info=True)


async def run_recorder_health() -> None:
    """Cada 30 min. E17: avisa en alerts si el grabador de libro/flujo/liquidaciones/funding está detenido."""
    try:
        from src.research.recorder_health import check_and_alert
        await check_and_alert()
    except Exception as e:
        log.error("recorder_health_failed", error=str(e), exc_info=True)


async def run_shadow_decisions_job() -> None:
    """Diario. Resuelve las decisiones en sombra (score y estrategias sin validar) y publica el resumen."""
    try:
        from src.research.shadow_decisions import run_shadow_decisions_report
        await run_shadow_decisions_report()
    except Exception as e:
        log.error("shadow_decisions_report_failed", error=str(e), exc_info=True)


async def update_attention_levels() -> None:
    """Cada 15 min. Evalúa qué nivel de atención merece cada símbolo."""
    try:
        from src.orchestrator.adaptive_monitor import update_attention_levels
        await update_attention_levels()
    except Exception as e:
        log.error("attention_update_failed", error=str(e), exc_info=True)


async def run_adaptive_scan() -> None:
    """Cada 5 min. Escanea activos en modo watching/active con timeframes más cortos."""
    try:
        from src.orchestrator.adaptive_monitor import run_adaptive_scan
        await run_adaptive_scan()
    except Exception as e:
        log.error("adaptive_scan_failed", error=str(e), exc_info=True)


async def run_sentiment_scan() -> None:
    """Cada 30 min. Corre el provider de sentimiento configurado."""
    try:
        from src.sentiment.job import run_sentiment_scan
        await run_sentiment_scan()
    except Exception as e:
        log.error("sentiment_scan_failed", error=str(e), exc_info=True)


async def evaluate_pending_predictions() -> None:
    """Cada 15 min. Evalúa predicciones cuya ventana expiró."""
    try:
        from src.predictions.evaluator import evaluate_predictions
        await evaluate_predictions()
    except Exception as e:
        log.error("prediction_eval_failed", error=str(e), exc_info=True)


async def run_auto_tuner() -> None:
    """Cada 6h. Auto-learning: analiza performance y ajusta parámetros."""
    try:
        from src.learning.auto_tuner import run_auto_tuner
        summary = await run_auto_tuner()
        log.info("auto_tuner_done", **{k: v for k, v in summary.items() if k != "best_conditions" and k != "worst_conditions" and k != "recommendations"})
    except Exception as e:
        log.error("auto_tuner_failed", error=str(e), exc_info=True)


# ============================================================
# FEAR & GREED — CONTEXTO DE MERCADO
# ============================================================

async def fetch_fear_greed() -> None:
    """Cada 4h. Obtiene Fear & Greed Index, lo transforma a escala dual y lo guarda."""
    try:
        from src.data.fear_greed import fetch_fear_greed as _fetch
        from src.core.db import get_db

        result = await _fetch()
        if result is None:
            return

        db = get_db()
        await db.insert("market_context", {
            "indicator": "fear_greed",
            "data": result.to_dict(),
        })
        runtime_set("market", "fear_greed", result.to_dict())
        log.info("fear_greed_saved", fear=result.fear, greed=result.greed, label=result.label)
    except Exception as e:
        log.error("fear_greed_failed", error=str(e), exc_info=True)


# ============================================================
# ROLLOVER / BACKUP / REPORTS
# ============================================================

async def _trend_gate_blocks(pool_cfg: dict, symbol: str, asset_class: str):
    """Compuerta de tendencia para longs nuevos. Devuelve el TrendState si BLOQUEA, None si deja pasar.

    Solo aplica a cripto y respeta pool_cfg["trend_gate"] (enabled default True, bars default 100).
    Compartido por _evaluate_pool y evaluate_strategies para que no diverjan.
    """
    gate_cfg = pool_cfg.get("trend_gate") or {}
    if asset_class != "crypto" or not gate_cfg.get("enabled", True):
        return None
    from src.risk import trend_gate
    trend = await trend_gate.long_allowed(symbol, int(gate_cfg.get("bars", 100)))
    return None if trend.ok else trend


async def evaluate_strategies() -> None:
    """
    Corre todas las estrategias habilitadas sobre todos los símbolos del universo
    del pool asignado. Guarda señales en strategy_signals. Las señales viables
    se convierten en decisiones de ese pool.
    """
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.strategies.registry import get_strategy
    from src.risk.sizing import compute_position_size
    from src.portfolio.manager import PortfolioManager

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()

    strategies_config = cfg.get("strategies.enabled", {})
    if not strategies_config:
        log.info("no_strategies_enabled")
        return

    portfolio = PortfolioManager()
    candle_cache: dict[tuple[str, str], list] = {}  # una lectura por símbolo/timeframe por corrida

    for strat_name, strat_cfg in strategies_config.items():
        if not strat_cfg.get("enabled", False):
            continue

        pools = strat_cfg.get("pools", ["tactical"])
        min_conf = strat_cfg.get("min_confidence", 70)
        params = strat_cfg.get("params", {})

        # Permite alias: la clave en config puede ser un nickname, strategy_class
        # apunta al nombre real registrado
        strategy_class_name = strat_cfg.get("strategy_class", strat_name)
        strategy = get_strategy(strategy_class_name, params)
        if strategy is None:
            log.warning("unknown_strategy", name=strategy_class_name, alias=strat_name)
            continue
        # Override del name para que la señal persista con el alias
        strategy.name = strat_name

        for pool_name in pools:
            pool_cfg = cfg.pool(pool_name)
            universe = pool_cfg.get("universe", [])
            timeframe = pool_cfg.get("timeframe", "1h")
            risk_limits = pool_cfg.get("risk_limits", {})
            stops_cfg = pool_cfg.get("stops", {})

            for symbol in universe:
                try:
                    # Las estrategias con EMA200 necesitan >=210 velas; pedimos 500
                    # para tener margen y matchear el límite de ingestión.
                    ck = (symbol, timeframe)
                    if ck not in candle_cache:
                        candle_cache[ck] = await db.select(
                            "ohlcv",
                            ["ts", "open", "high", "low", "close", "volume"],
                            filters={"symbol": symbol, "timeframe": timeframe},
                            order_by="-ts",
                            limit=500,
                        )
                    rows = candle_cache[ck]
                    if len(rows) < 50:
                        continue
                    df = pd.DataFrame(rows)
                    df["ts"] = pd.to_datetime(df["ts"])
                    for c in ["open", "high", "low", "close", "volume"]:
                        df[c] = pd.to_numeric(df[c])

                    signal = strategy.evaluate(df, symbol)

                    # Guardar la señal (incluso NONE para debug)
                    await db.insert("strategy_signals", {
                        "strategy_name": signal.strategy_name,
                        "symbol": signal.symbol,
                        "pool": pool_name,
                        "ts": signal.ts or _utc_now_iso(),
                        "action": signal.action,
                        "confidence": signal.confidence,
                        "entry_price": signal.entry_price,
                        "stop_price": signal.stop_price,
                        "target_price": signal.target_price,
                        "reasoning": signal.reasoning,
                        "metadata": signal.metadata,
                    })

                    if signal.action != "BUY":
                        continue
                    if signal.confidence < min_conf:
                        log.info("signal_below_confidence", strategy=strat_name, symbol=symbol, conf=signal.confidence)
                        continue

                    # Compuerta de tendencia (misma que _evaluate_pool): sin longs cripto bajo la media de 4h
                    trend = await _trend_gate_blocks(pool_cfg, symbol, pool_cfg.get("asset_class", "crypto"))
                    if trend is not None:
                        log.info("trend_gate_blocked", pool=pool_name, symbol=symbol, strategy=strat_name,
                                 reason=trend.reason)
                        continue

                    # ¿Ya hay posición?
                    if await portfolio.has_open_position(symbol, pool_name):
                        continue

                    equity = await portfolio.current_equity_pool(pool_name)
                    is_btc_eth = symbol in ("BTC/USDT", "ETH/USDT")
                    cur_pct = await portfolio.current_position_pct_pool(symbol, pool_name)

                    sizing = compute_position_size(
                        equity_usd=equity,
                        entry_price=signal.entry_price,
                        stop_price=signal.stop_price,
                        target_price=signal.target_price,
                        is_btc_or_eth=is_btc_eth,
                        current_position_pct=cur_pct,
                        max_risk_per_trade_pct=risk_limits.get("max_risk_per_trade_pct", 0.01),
                        max_position_pct=risk_limits.get("max_position_pct", 0.20),
                        max_position_btc_eth_pct=risk_limits.get("max_position_btc_eth_pct", 0.30),
                        min_position_size_usd=risk_limits.get("min_position_size_usd", 15),
                        min_profit_to_commission_ratio=stops_cfg.get("min_profit_to_commission_ratio", 3.0),
                    )
                    if not sizing.is_viable:
                        continue

                    open_count = len(await db.select("positions", filters={"pool": pool_name}))
                    if open_count >= risk_limits.get("max_open_positions", 2):
                        continue

                    from src.risk.entry_mode import SHADOW, strategy_entry_mode
                    mode = strategy_entry_mode(strat_cfg)
                    if mode == SHADOW and await _recent_entry_exists(db, symbol, pool_name, f"[{strat_name}]"):
                        continue

                    decision = {
                        "symbol": symbol,
                        "action": "BUY",
                        "score": signal.confidence,
                        "pool": pool_name,
                        "justification": f"[{strat_name}] {signal.reasoning}",
                        "risks": [],
                        "stop_price": signal.stop_price,
                        "target_price": signal.target_price,
                        "size_units": sizing.size_units,
                        "notional_usd": sizing.notional_usd,
                        "entry_price": signal.entry_price,
                        "requires_confirmation": False,
                    }

                    await _submit_entry(db, decision, pool_name, mode, f"estrategia {strat_name}")
                    log.info("strategy_decision", strategy=strat_name, pool=pool_name, symbol=symbol,
                             conf=signal.confidence, mode=mode)

                except Exception as e:
                    log.error("strategy_eval_failed", strategy=strat_name, symbol=symbol, error=str(e), exc_info=True)


async def process_backtest_queue() -> None:
    """
    Revisa backtest_jobs en estado pending, los ejecuta, guarda resultado,
    y linkea el result_id al job.
    """
    from src.core.db import get_db
    from src.strategies.registry import get_strategy
    from src.backtest.engine import BacktestEngine

    db = get_db()
    pending = await db.select("backtest_jobs", filters={"status": "pending"}, limit=5)
    if not pending:
        return

    for job in pending:
        try:
            await db.update("backtest_jobs",
                {"status": "running", "started_at": _utc_now_iso()},
                {"id": job["id"]})

            strat_name = job["strategy_name"]
            symbol = job["symbol"]
            timeframe = job["timeframe"]
            capital = float(job["initial_capital"])
            risk_pct = float(job["risk_per_trade_pct"])
            params = job.get("params_override") or {}

            strategy = get_strategy(strat_name, params)
            if strategy is None:
                raise ValueError(f"Strategy {strat_name} not found")

            rows = await db.select(
                "ohlcv",
                filters={"symbol": symbol, "timeframe": timeframe},
                order_by="ts",
                limit=5000,
            )
            if len(rows) < 100:
                raise ValueError(f"Insufficient data: {len(rows)} rows")

            df = pd.DataFrame(rows)
            engine = BacktestEngine(initial_capital=capital, risk_per_trade_pct=risk_pct)
            result = engine.run(strategy, df, symbol, timeframe)

            saved = await db.insert("backtest_results", {
                "strategy_name": result.strategy_name,
                "symbol": result.symbol,
                "timeframe": result.timeframe,
                "start_date": result.start_date,
                "end_date": result.end_date,
                "initial_capital": result.initial_capital,
                "final_capital": result.final_capital,
                "total_return_pct": result.total_return_pct,
                "total_trades": result.total_trades,
                "winning_trades": result.winning_trades,
                "losing_trades": result.losing_trades,
                "win_rate": result.win_rate,
                "profit_factor": min(result.profit_factor, 999.99),
                "sharpe_ratio": result.sharpe_ratio,
                "max_drawdown_pct": result.max_drawdown_pct,
                "avg_win_usd": result.avg_win_usd,
                "avg_loss_usd": result.avg_loss_usd,
                "avg_hold_hours": result.avg_hold_hours,
                "params": strategy.params,
                "trades_detail": [t.__dict__ for t in result.trades[:100]],
            })

            await db.update("backtest_jobs",
                {"status": "done", "completed_at": _utc_now_iso(), "result_id": saved["id"]},
                {"id": job["id"]})

            log.info("backtest_job_done", job_id=job["id"], strategy=strat_name, symbol=symbol, trades=result.total_trades)

        except Exception as e:
            await db.update("backtest_jobs",
                {"status": "failed", "completed_at": _utc_now_iso(), "error_message": str(e)},
                {"id": job["id"]})
            log.error("backtest_job_failed", job_id=job["id"], error=str(e), exc_info=True)


async def rollover_daily_dd() -> None: log.info("dd_daily_rollover")
async def rollover_weekly_dd() -> None: log.info("dd_weekly_rollover")
async def backup_db() -> None: log.info("backup_skipped")

async def daily_report() -> None:
    from src.core.db import get_db
    db = get_db()
    trades = await db.select("trades")
    log.info("daily_report", trades_total=len(trades))

async def weekly_review() -> None:
    log.info("weekly_review")

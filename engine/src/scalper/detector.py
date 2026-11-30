"""
Detector de oportunidades de scalping.

Corre cada ~3 min sobre la watchlist: calcula el scalp score de cada símbolo,
actualiza el radar (scalper_scan) y, si supera el umbral:
  - emite UNA alerta accionable (cooldown por símbolo, silenciada con sesión viva)
  - si auto_start está habilitado, lanza una sesión sobre el mejor candidato,
    sujeto a los frenos de auto-inicio (máx. por 24h, separación mínima,
    pérdida acumulada 24h, kill switch).
"""
from datetime import datetime, timedelta, timezone
import pandas as pd
import structlog
from src.scalper.indicators import merged_params, scalp_score
log = structlog.get_logger()

# Cache BTC candles for correlation detection (refreshed each scan cycle)
_btc_cache: pd.DataFrame | None = None

def _import_anticipator():
    """Lazy import to avoid crashing scan if anticipator has issues."""
    try:
        from src.scalper.anticipator import run_all_detectors, anticipation_score_boost
        return run_all_detectors, anticipation_score_boost
    except Exception as e:
        log.warning("anticipator_import_failed", error=str(e))
        return None, None

AUTO_DEFAULTS = {
    "enabled": True, "duration_min": 30, "capital_usd": 25, "max_trades": 5,
    "max_sessions_24h": 8, "min_gap_min": 15, "loss_limit_24h_usd": 2.0,
    "max_concurrent": 2,
}


async def _get_fear_greed(store) -> int | None:
    """Read the latest fear & greed index from features (any symbol, it's global)."""
    try:
        from src.core.db import get_db
        db = get_db()
        rows = await db.select("features", ["fear_greed"], {}, order_by="-ts", limit=1)
        if rows and rows[0].get("fear_greed") is not None:
            return int(rows[0]["fear_greed"])
    except Exception:
        pass
    return None


async def scan(store, market, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    raw = await store.config() or {}
    if not raw.get("detector_enabled", True):
        return []
    p = merged_params(raw)
    watchlist = raw.get("watchlist") or ["BTC/USDT", "ETH/USDT"]
    live_sessions = await store.live_sessions()
    live_symbols = {s["symbol"] for s in live_sessions}
    max_concurrent = int((raw.get("auto_start") or {}).get("max_concurrent", AUTO_DEFAULTS["max_concurrent"]))
    slots_free = max_concurrent - len(live_sessions)
    alerted, candidates = [], []

    # Track persistent signals and anticipatory detectors
    global _btc_cache
    persistent_symbols = set()

    # Pre-fetch BTC candles for correlation detection (once per scan cycle)
    try:
        if "BTC/USDT" in watchlist:
            _btc_cache = await market.fetch_candles("BTC/USDT", 400)
    except Exception:
        pass

    for symbol in watchlist:
        try:
            df = await market.fetch_candles(symbol, 400)
            score, comp, note, _bias = scalp_score(df, p)
            price = float(pd.to_numeric(df["close"]).iloc[-1]) if len(df) else None

            # ── Anticipatory signals: boost the score when patterns predict movement ──
            btc_df = _btc_cache if symbol != "BTC/USDT" and _btc_cache is not None else None
            try:
                _run_det, _score_boost = _import_anticipator()
                if not _run_det:
                    raise ImportError("anticipator not available")
                anticipation_signals = _run_det(df, btc_df=btc_df)
                boost, boost_reason = _score_boost(anticipation_signals)
                if boost > 0:
                    score = min(100, score + boost)
                    note = f"{note} · {boost_reason}" if note else boost_reason
                    comp["anticipation_boost"] = boost
                    comp["anticipation_signals"] = [s.name for s in anticipation_signals]
                    log.info("scalper_anticipation", symbol=symbol, boost=boost,
                             signals=[s.detail for s in anticipation_signals],
                             new_score=round(score, 1))
            except Exception as e:
                log.debug("scalper_anticipation_skip", symbol=symbol, error=str(e))

            # ── Dynamic rules: apply learned patterns to adjust score ──
            try:
                from src.learning.dynamic_rules import apply_dynamic_rules
                rule_boost, rule_reason = await apply_dynamic_rules(store.db, symbol, df, pool="scalper")
                if rule_boost != 0:
                    score = max(0, min(100, score + rule_boost))
                    note = f"{note} · {rule_reason}" if note else rule_reason
                    comp["dynamic_rule_boost"] = rule_boost
                    log.info("scalper_dynamic_rule", symbol=symbol, boost=rule_boost, reason=rule_reason)
            except Exception as e:
                log.debug("scalper_dynamic_rule_skip", symbol=symbol, error=str(e))

            # ── Candle pattern detection: boost score when strong patterns align ──
            try:
                from src.patterns.candle_watcher import scan_candles
                candle_dicts = df.tail(30).reset_index().to_dict("records")
                atr_val = float(df["close"].diff().abs().rolling(14).mean().iloc[-1]) if len(df) >= 15 else 0
                candle_signals = scan_candles(candle_dicts, atr_val, symbol, "1m")
                strong_patterns = [cs for cs in candle_signals if cs.confidence >= 65]
                if strong_patterns:
                    best = max(strong_patterns, key=lambda x: x.confidence)
                    candle_boost = min(15, best.confidence // 5)  # 65→13, 80→16 (capped at 15)
                    score = max(0, min(100, score + candle_boost))
                    pattern_note = f"🕯 {best.pattern}({best.bias},{best.confidence}%) +{candle_boost}pts"
                    note = f"{note} · {pattern_note}" if note else pattern_note
                    comp["candle_pattern"] = best.pattern
                    comp["candle_confidence"] = best.confidence
                    comp["candle_boost"] = candle_boost
                    log.info("scalper_candle_pattern", symbol=symbol, pattern=best.pattern,
                             bias=best.bias, confidence=best.confidence, boost=candle_boost)
            except Exception as e:
                log.debug("scalper_candle_skip", symbol=symbol, error=str(e))

            # ── Similarity check: adjust score based on historical win rate of similar setups ──
            try:
                from src.learning.similarity import compute_current_fingerprint, find_similar_trades
                current_fp = compute_current_fingerprint(df)
                if current_fp:
                    sim_result = await find_similar_trades(store.db, current_fp, pool="scalper")
                    sim_adj = sim_result.get("score_adjustment", 0)
                    if sim_adj != 0:
                        score = max(0, min(100, score + sim_adj))
                        sim_wr = sim_result.get("win_rate", 0)
                        sim_note = f"similitud {sim_result['similar_count']} trades WR={sim_wr*100:.0f}% ({sim_adj:+d}pts)"
                        note = f"{note} · {sim_note}" if note else sim_note
                        comp["similarity_adjustment"] = sim_adj
                        comp["similarity_win_rate"] = sim_wr
            except Exception as e:
                log.debug("scalper_similarity_skip", symbol=symbol, error=str(e))

            # Check if this symbol was already above threshold in the previous scan
            prev_scan = await store.get_scan(symbol) if hasattr(store, 'get_scan') else None
            prev_above = prev_scan and float(prev_scan.get("score", 0)) >= p["alert_threshold"] if prev_scan else False

            consec = 0
            try:
                if prev_above and score >= p["alert_threshold"]:
                    consec = int(prev_scan.get("consecutive_hits") or 0) + 1
                elif score >= p["alert_threshold"]:
                    consec = 1
            except Exception:
                consec = 0

            await store.upsert_scan({
                "symbol": symbol, "score": score, "components": comp, "price": price,
                "note": note, "updated_at": now.isoformat(),
                "consecutive_hits": consec,
            })

            # ── Timing prediction for high-score symbols ──
            if score >= p["alert_threshold"]:
                try:
                    from src.learning.timing_predictor import predict_timing
                    timing = await predict_timing(store.db, symbol, df, pool="scalper")
                    if timing and timing.confidence >= 40:
                        comp["timing_prediction"] = {
                            "setup": timing.setup_type,
                            "est_min": timing.estimated_minutes,
                            "est_range": timing.estimated_range_pct,
                            "direction": timing.direction,
                            "confidence": timing.confidence,
                        }
                        timing_note = f"⏱ {timing.setup_type}: ~{timing.estimated_minutes:.0f}min → {timing.estimated_range_pct:.1f}%"
                        note = f"{note} · {timing_note}" if note else timing_note
                except Exception as e:
                    log.debug("timing_prediction_skip", symbol=symbol, error=str(e))

            if score < p["alert_threshold"]:
                continue
            # Skip symbols that already have an active session
            if symbol in live_symbols:
                continue

            # Mark as persistent if above threshold 2+ consecutive scans
            if prev_above:
                persistent_symbols.add(symbol)

            # Also check 5m candles — use the better timeframe
            best_tf = "1m"
            try:
                df5 = await market.fetch_candles(symbol, 200, timeframe="5m")
                score5, comp5, note5, _bias5 = scalp_score(df5, p)
                if score5 > score:
                    best_tf = "5m"
                    log.info("scalper_5m_better", symbol=symbol, score_1m=round(score, 1),
                             score_5m=round(score5, 1))
            except Exception:
                pass  # 5m fetch failed, stick with 1m

            candidates.append({"symbol": symbol, "score": score, "persistent": symbol in persistent_symbols,
                               "timeframe": best_tf})
            last = await store.last_opportunity_at(symbol)
            if last and (now - last).total_seconds() / 60 < p["alert_cooldown_min"]:
                continue
            await store.insert_opportunity({"symbol": symbol, "score": score, "components": comp, "price": price})
            # Only create alert for exceptional opportunities (≥90)
            # Normal opportunities are visible in the radar — no need to spam alerts
            if score >= 90:
                await store.insert_alert(
                    "info", "scalper_opportunity", f"[scalper] {symbol} — oportunidad excepcional (score {score:.0f})",
                    f"Vol {comp.get('vol_ratio')}× · ATR {comp.get('atr_pct')}% · ADX {comp.get('adx')} · rango 5m {comp.get('range5_pct')}%",
                    {"symbol": symbol, "score": score, "href": f"/scalper?symbol={symbol}"},
                )
            alerted.append({"symbol": symbol, "score": score})
            log.info("scalper_opportunity", symbol=symbol, score=score)
        except Exception as e:
            log.error("scalper_scan_failed", symbol=symbol, error=str(e))

    if candidates:
        has_persistent = any(c.get("persistent") for c in candidates)
        log.info("scalper_candidates_found", count=len(candidates),
                 symbols=[c["symbol"] for c in candidates],
                 scores=[c["score"] for c in candidates],
                 persistent=[c["symbol"] for c in candidates if c.get("persistent")],
                 slots_free=slots_free)
        if slots_free > 0:
            launched = await _maybe_auto_start(store, raw, candidates, now, slots=slots_free,
                                               has_persistent=has_persistent)
            if not launched:
                log.info("scalper_auto_start_skipped", candidates=len(candidates))
        else:
            log.info("scalper_auto_start_skipped", reason="all_slots_full",
                     active=len(live_sessions), max=max_concurrent)
    return alerted


async def _maybe_auto_start(store, raw: dict, candidates: list[dict], now: datetime,
                            slots: int = 1, has_persistent: bool = False) -> str | None:
    """Lanza sesiones sobre los mejores candidatos hasta llenar slots. Devuelve primer símbolo lanzado o None."""
    auto = {**AUTO_DEFAULTS, **(raw.get("auto_start") or {})}
    if not auto["enabled"]:
        log.info("scalper_auto_skip", reason="disabled")
        return None
    if await store.kill_active():
        log.info("scalper_auto_skip", reason="kill_switch")
        return None

    # Log Fear & Greed for context (entry mode adapts automatically)
    fg = await _get_fear_greed(store)
    if fg is not None:
        log.info("scalper_auto_start_context", fear_greed=fg,
                 mode="both (RSI+momentum)" if fg < 25 else "auto")

    recent = await store.sessions_since(now - timedelta(hours=24))
    autos = [s for s in recent if s.get("auto") and s.get("status") != "rejected"]
    if len(autos) >= int(auto["max_sessions_24h"]):
        log.info("scalper_auto_skip", reason="max_sessions_24h")
        return None
    pnl_24h = sum(float(s.get("realized_pnl_usd") or 0) for s in autos)
    if pnl_24h <= -float(auto["loss_limit_24h_usd"]):
        log.info("scalper_auto_skip", reason="loss_limit_24h", pnl=pnl_24h)
        return None
    # Min gap between sessions — BYPASSED for persistent signals (2+ consecutive scans)
    ended = [pd.to_datetime(s["ended_at"], utc=True).to_pydatetime() for s in recent if s.get("ended_at")]
    if ended and (now - max(ended)).total_seconds() / 60 < float(auto["min_gap_min"]):
        if has_persistent:
            log.info("scalper_gap_bypassed", reason="persistent_signal",
                     gap_min=round((now - max(ended)).total_seconds() / 60, 1),
                     required=auto["min_gap_min"])
        else:
            log.info("scalper_auto_skip", reason="min_gap")
            return None

    # Sort candidates by score descending, launch up to `slots`
    sorted_cands = sorted(candidates, key=lambda c: c["score"], reverse=True)
    first_launched = None
    remaining_slots = min(slots, int(auto["max_sessions_24h"]) - len(autos))

    for cand in sorted_cands:
        if remaining_slots <= 0:
            break
        log.info("scalper_auto_start_attempting", symbol=cand["symbol"], score=cand["score"],
                 auto_config=auto, recent_autos=len(autos), remaining_slots=remaining_slots)
        try:
            tf = cand.get("timeframe", "1m")
            await store.insert_session({
                "symbol": cand["symbol"], "duration_min": int(auto["duration_min"]),
                "max_capital_usd": float(auto["capital_usd"]), "max_trades": int(auto["max_trades"]),
                "status": "requested", "auto": True, "requested_at": now.isoformat(),
                "last_note": f"auto-inicio por score {cand['score']:.0f} ({tf})",
                "params": {"timeframe": tf},
            })
            log.info("scalper_auto_started", symbol=cand["symbol"], score=cand["score"])
            await store.insert_alert(
                "info", "scalper", f"[scalper] Auto-start · {cand['symbol']} (score {cand['score']:.0f})",
                f"Sesión automática iniciada: {int(auto['duration_min'])} min, ${float(auto['capital_usd'])}, máx {int(auto['max_trades'])} trades",
                {"symbol": cand["symbol"], "score": cand["score"], "auto": True},
            )
            if not first_launched:
                first_launched = cand["symbol"]
            remaining_slots -= 1
        except Exception as e:
            log.error("scalper_auto_start_failed", error=str(e), exc_info=True,
                      symbol=cand["symbol"], score=cand["score"])
            try:
                await store.insert_alert(
                    "error", "scalper", f"[scalper] Auto-start falló · {cand['symbol']}",
                    f"Score {cand['score']:.0f} pero no pudo crear sesión: {str(e)[:200]}",
                    {"symbol": cand["symbol"], "score": cand["score"], "error": str(e)[:200]},
                )
            except Exception:
                pass
    return first_launched

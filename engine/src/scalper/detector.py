"""
Radar del scalper.

Corre cada ~3 min sobre la watchlist y publica, por símbolo, la PROBABILIDAD de un movimiento
grande en las próximas 4 horas (src.forecast.volatility). El score del radar es esa probabilidad
en porcentaje: es un número calibrado (cuando dice 40%, pasa ~40% de las veces) y no dice nada
sobre el sentido del movimiento.

Hasta dic-2026 el score era una suma de puntos por indicadores, patrones de velas, señales de
"anticipación" (squeeze, acumulación) y ajustes aprendidos. El estudio de anticipación mostró que
ninguno de esos elementos predice el sentido y que la compresión predice MENOS movimiento, no más,
así que se quitaron del score. scalp_score se sigue calculando: sus componentes se muestran en el
radar y eligen entre 1m y 5m.

Si la probabilidad supera vol_alert_prob:
  - registra la oportunidad (cooldown por símbolo, silenciada con sesión viva)
  - si auto_start está habilitado, lanza una sesión sobre el mejor candidato,
    sujeto a los frenos de auto-inicio (máx. por 24h, separación mínima,
    pérdida acumulada 24h, kill switch).
"""
from datetime import datetime, timedelta, timezone
import pandas as pd
import structlog
from src.scalper.indicators import merged_params, scalp_score
from src.forecast import volatility as volf
log = structlog.get_logger()

# Velas de 1h por símbolo para el pronóstico. Cambian una vez por hora: se refrescan cada 10 min.
_H1_TTL_SEC = 600
_h1_cache: dict[str, tuple[datetime, pd.DataFrame]] = {}


async def _closed_1h(market, symbol: str, now: datetime) -> pd.DataFrame | None:
    """Últimas ~1000 velas de 1h CERRADAS, con índice datetime UTC (hora de apertura)."""
    hit = _h1_cache.get(symbol)
    if hit and (now - hit[0]).total_seconds() < _H1_TTL_SEC:
        return hit[1]
    try:
        raw = await market.fetch_candles(symbol, 1000, timeframe="1h")
    except Exception as e:
        log.warning("radar_1h_fetch_failed", symbol=symbol, error=str(e))
        return hit[1] if hit else None
    df = raw[["ts", "open", "high", "low", "close", "volume"]].copy()
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df = df.drop_duplicates("ts").set_index("ts").sort_index().astype(float)
    df = df[df.index + pd.Timedelta(hours=1) <= pd.Timestamp(now)]   # la vela en formación no entra al modelo
    _h1_cache[symbol] = (now, df)
    return df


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

    persistent_symbols = set()
    threshold = float(p["vol_alert_prob"])          # % de probabilidad a partir del cual hay alerta

    btc_1h = await _closed_1h(market, "BTC/USDT", now)

    for symbol in watchlist:
        try:
            df = await market.fetch_candles(symbol, 400)
            base_score, comp, _base_note, _bias = scalp_score(df, p)
            price = float(pd.to_numeric(df["close"]).iloc[-1]) if len(df) else None
            comp["scalp_score"] = round(float(base_score), 1)

            h1 = await _closed_1h(market, symbol, now)
            fc = volf.forecast(h1, btc_1h) if h1 is not None else None
            if fc is None:
                score = 0.0
                note = "sin historia suficiente de 1h para pronosticar (hacen falta ~35 días)"
            else:
                score = round(fc.prob * 100, 1)
                d = fc.drivers
                comp["vol_forecast"] = {
                    "prob_pct": score, "move_pct": round(fc.move_pct, 2), "horizon_h": volf.HORIZON_H,
                    "base_rate_pct": round(fc.base_rate * 100, 1), "lift": round(fc.lift, 2),
                    "as_of": fc.as_of.isoformat(), "drivers": d,
                }
                note = (f"{score:.0f}% de probabilidad de un movimiento de ±{fc.move_pct:.1f}% o más en {volf.HORIZON_H}h "
                        f"({fc.lift:.1f}× lo habitual) · sin sesgo de dirección"
                        f" · volatilidad 24h {d.get('volatilidad_24h_vs_30d')}× · volumen 24h {d.get('volumen_24h_vs_30d')}× su promedio")

            # Check if this symbol was already above threshold in the previous scan
            prev_scan = await store.get_scan(symbol) if hasattr(store, 'get_scan') else None
            prev_above = prev_scan and float(prev_scan.get("score", 0)) >= threshold if prev_scan else False

            consec = 0
            try:
                if prev_above and score >= threshold:
                    consec = int(prev_scan.get("consecutive_hits") or 0) + 1
                elif score >= threshold:
                    consec = 1
            except Exception:
                consec = 0

            await store.upsert_scan({
                "symbol": symbol, "score": score, "components": comp, "price": price,
                "note": note, "updated_at": now.isoformat(),
                "consecutive_hits": consec,
            })

            if score < threshold:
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
                if score5 > base_score:
                    best_tf = "5m"
                    log.info("scalper_5m_better", symbol=symbol, score_1m=round(base_score, 1),
                             score_5m=round(score5, 1))
            except Exception:
                pass  # 5m fetch failed, stick with 1m

            candidates.append({"symbol": symbol, "score": score, "persistent": symbol in persistent_symbols,
                               "timeframe": best_tf})
            last = await store.last_opportunity_at(symbol)
            if last and (now - last).total_seconds() / 60 < p["alert_cooldown_min"]:
                continue
            await store.insert_opportunity({"symbol": symbol, "score": score, "components": comp, "price": price})
            # Alerta solo para probabilidades excepcionales; el resto se ve en el radar
            if score >= float(p["vol_alert_exceptional"]) and fc is not None:
                await store.insert_alert(
                    "info", "scalper_opportunity", f"[radar] {symbol} — {score:.0f}% de probabilidad de movimiento grande en {volf.HORIZON_H}h",
                    f"Movimiento esperado de ±{fc.move_pct:.1f}% o más, sin sesgo de dirección. "
                    f"Volatilidad 24h {fc.drivers.get('volatilidad_24h_vs_30d')}× · volumen 24h {fc.drivers.get('volumen_24h_vs_30d')}× su promedio de 30 días.",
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
                "last_note": f"auto-inicio: {cand['score']:.0f}% prob. de movimiento grande en 4h ({tf})",
                "params": {"timeframe": tf},
            })
            log.info("scalper_auto_started", symbol=cand["symbol"], score=cand["score"])
            await store.insert_alert(
                "info", "scalper", f"[scalper] Auto-start · {cand['symbol']} ({cand['score']:.0f}% prob. de movimiento)",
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
                    f"Probabilidad {cand['score']:.0f}% pero no pudo crear sesión: {str(e)[:200]}",
                    {"symbol": cand["symbol"], "score": cand["score"], "error": str(e)[:200]},
                )
            except Exception:
                pass
    return first_launched

"""
Monitor de pattern triggers — verifica condiciones de confirmación y ejecuta.

Corre cada ~1 min. Para cada trigger en estado 'watching':
  1. Obtiene velas recientes del símbolo
  2. Verifica la condición de disparo (breakout, RSI cross, etc.)
  3. Si se confirma → crea decisión y ejecuta (o solo alerta)
  4. Si expiró → marca como expired

Tipos de trigger:
  - breakout_above: cierre por encima de trigger_price (con volumen)
  - breakout_below: cierre por debajo de trigger_price (con volumen)
  - rsi_cross_above: RSI cruza arriba de trigger_rsi
  - rsi_cross_below: RSI cruza abajo de trigger_rsi
  - price_touch: precio toca trigger_price (mecha o cierre)
"""
import uuid
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import structlog

from src.patterns.alert_policy import should_alert

log = structlog.get_logger()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat()


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains, losses = 0.0, 0.0
    for i in range(len(closes) - period, len(closes)):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses -= diff
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return 100 - 100 / (1 + rs)


async def run_trigger_monitor() -> None:
    """Job principal: verifica todos los triggers activos."""
    from src.core.db import get_db
    db = get_db()

    try:
        # Obtener triggers activos
        triggers = await _watching_triggers(db)
        if not triggers:
            return

        now = _utc_now()
        for trigger in triggers:
            try:
                await _check_trigger(db, trigger, now)
            except Exception as e:
                log.error("trigger_check_failed", trigger_id=trigger["id"], error=str(e))

    except Exception as e:
        log.error("trigger_monitor_failed", error=str(e))


# Egress: leer todas las columnas de ~200 triggers 'watching' cada minuto eran ~0,2 GB/día. Un trigger
# 'watching' no se edita (solo cambia de estado al expirar o dispararse), así que cada minuto se piden
# solo los id y las filas completas únicamente de los id nuevos. Cada _WATCHING_RESYNC_SEC se relee todo.
_WATCHING_RESYNC_SEC = 3600
_watching_cache: dict = {"rows": {}, "synced": 0.0}


async def _watching_triggers(db) -> list[dict]:
    import time
    now = time.monotonic()
    cache = _watching_cache
    if not cache["synced"] or now - cache["synced"] >= _WATCHING_RESYNC_SEC:
        rows = await db.select("pattern_triggers", filters={"status": "watching"})
        cache["rows"] = {r["id"]: r for r in rows}
        cache["synced"] = now
        return list(cache["rows"].values())
    ids = [r["id"] for r in await db.select("pattern_triggers", ["id"], {"status": "watching"})]
    known = cache["rows"]
    new_ids = [i for i in ids if i not in known]
    for k in range(0, len(new_ids), 100):
        chunk = new_ids[k:k + 100]
        res = db.client.table("pattern_triggers").select("*").in_("id", chunk).eq("status", "watching").execute()
        for r in res.data or []:
            known[r["id"]] = r
    live = set(ids)
    cache["rows"] = {i: known[i] for i in ids if i in known and i in live}
    return list(cache["rows"].values())


_CANDLE_TTL_SEC = 300
_candle_cache: dict[tuple[str, str], tuple[float, list]] = {}


async def _candles_cached(db, symbol: str, timeframe: str) -> list:
    import time
    key = (symbol, timeframe)
    hit = _candle_cache.get(key)
    # Velas de 1h o más solo cambian con la ingesta horaria; las menores (5m/15m) se refrescan cada tick
    ttl = _CANDLE_TTL_SEC if timeframe.endswith(("h", "d", "w")) else 55
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    rows = await db.select(
        "ohlcv",
        ["ts", "open", "high", "low", "close", "volume"],
        filters={"symbol": symbol, "timeframe": timeframe},
        order_by="-ts",
        limit=50,
    )
    _candle_cache[key] = (time.time(), rows)
    return rows


async def _check_trigger(db, trigger: dict, now: datetime) -> None:
    trigger_id = trigger["id"]
    symbol = trigger["symbol"]
    timeframe = trigger.get("timeframe", "1h")

    # Verificar expiración
    expires_at = trigger.get("expires_at")
    if expires_at:
        exp = pd.to_datetime(expires_at, utc=True).to_pydatetime()
        if now > exp:
            await db.update("pattern_triggers",
                {"status": "expired", "trigger_detail": "Expiró sin confirmarse"},
                {"id": trigger_id})
            log.info("trigger_expired", id=trigger_id, symbol=symbol)
            return

    # Obtener velas (cache compartido: muchos triggers miran el mismo símbolo/timeframe y las
    # velas en la DB solo cambian con la ingesta; antes eran ~275k lecturas/día de egress)
    candles = await _candles_cached(db, symbol, timeframe)
    if not candles or len(candles) < 5:
        return

    candles_asc = sorted(candles, key=lambda c: c["ts"])
    closes = [float(c["close"]) for c in candles_asc]
    last = candles_asc[-1]
    last_close = float(last["close"])
    last_high = float(last["high"])
    last_low = float(last["low"])
    last_volume = float(last.get("volume", 0))

    # Volumen promedio
    avg_vol = np.mean([float(c.get("volume", 0)) for c in candles_asc[-21:-1]]) if len(candles_asc) >= 21 else last_volume
    vol_ok = not trigger.get("require_volume", True) or (avg_vol > 0 and last_volume >= avg_vol)

    # Verificar condición según tipo
    trigger_type = trigger["trigger_type"]
    trigger_price = float(trigger["trigger_price"]) if trigger.get("trigger_price") else None
    trigger_rsi = float(trigger["trigger_rsi"]) if trigger.get("trigger_rsi") else None
    confirmed = False
    detail = ""

    if trigger_type == "breakout_above" and trigger_price:
        if last_close > trigger_price and vol_ok:
            confirmed = True
            vol_ratio = last_volume / avg_vol if avg_vol > 0 else 1
            detail = f"Breakout confirmado: cierre {last_close:.2f} > {trigger_price:.2f} con volumen {vol_ratio:.1f}×"

    elif trigger_type == "breakout_below" and trigger_price:
        if last_close < trigger_price and vol_ok:
            confirmed = True
            vol_ratio = last_volume / avg_vol if avg_vol > 0 else 1
            detail = f"Quiebre confirmado: cierre {last_close:.2f} < {trigger_price:.2f} con volumen {vol_ratio:.1f}×"

    elif trigger_type == "rsi_cross_above" and trigger_rsi:
        rsi_now = _rsi(closes, 14)
        rsi_prev = _rsi(closes[:-1], 14) if len(closes) > 1 else rsi_now
        if rsi_prev <= trigger_rsi and rsi_now > trigger_rsi:
            confirmed = True
            detail = f"RSI cruzó arriba de {trigger_rsi:.0f}: {rsi_prev:.1f} → {rsi_now:.1f}"

    elif trigger_type == "rsi_cross_below" and trigger_rsi:
        rsi_now = _rsi(closes, 14)
        rsi_prev = _rsi(closes[:-1], 14) if len(closes) > 1 else rsi_now
        if rsi_prev >= trigger_rsi and rsi_now < trigger_rsi:
            confirmed = True
            detail = f"RSI cruzó abajo de {trigger_rsi:.0f}: {rsi_prev:.1f} → {rsi_now:.1f}"

    elif trigger_type == "price_touch" and trigger_price:
        if last_low <= trigger_price <= last_high:
            confirmed = True
            detail = f"Precio tocó nivel {trigger_price:.2f} (rango {last_low:.2f}–{last_high:.2f})"

    if not confirmed:
        return

    # ¡Trigger confirmado!
    log.info("trigger_confirmed", id=trigger_id, symbol=symbol, detail=detail)

    action = trigger.get("action", "ALERT_ONLY")
    pool = trigger.get("pool", "tactical")

    # ══════════════════════════════════════════════════════════
    # SAFETY: Pattern triggers ALWAYS alert, NEVER auto-execute.
    # Execution with score=0 caused 19 consecutive losses.
    # Patterns inform decisions — the scoring system executes.
    # ══════════════════════════════════════════════════════════
    await db.update("pattern_triggers",
        {"status": "triggered", "triggered_at": _utc_now_iso(), "trigger_detail": detail},
        {"id": trigger_id})
    # El trigger queda registrado (medición en sombra). El aviso solo sale si el patrón tiene ventaja validada.
    if should_alert(trigger.get("pattern_name"), trigger.get("bias")):
        await db.insert("alerts", {
            "level": "info",
            "category": "pattern",
            "title": f"[patrón] {trigger['pattern_name']} confirmado · {symbol}",
            "message": detail,
            "metadata": {"trigger_id": trigger_id, "symbol": symbol, "href": f"/charts?symbol={symbol}"},
        })
    log.info("trigger_alert_only", symbol=symbol, pattern=trigger["pattern_name"],
             original_action=action, detail=detail)
    return  # NEVER auto-execute — scoring system handles execution

    # ══════════════════════════════════════════════════════════
    # MARKET QUALITY FILTERS — only trade in favorable conditions
    # ══════════════════════════════════════════════════════════
    try:
        # A. Regime + Fear & Greed filter
        features_rows = await db.select(
            "features", ["fear_greed", "regime", "rsi", "adx"],
            {"symbol": "BTC/USDT"}, order_by="-ts", limit=1
        )
        if features_rows:
            fg = int(features_rows[0].get("fear_greed", 50))
            regime = features_rows[0].get("regime", "neutral")
            btc_rsi = float(features_rows[0].get("rsi", 50))

            # Block LONG trades when market is extremely fearful + risk_off
            is_long = action in ("BUY", "LONG")
            if is_long and fg < 15 and regime == "risk_off":
                block_msg = f"Mercado en MIEDO EXTREMO (F&G={fg}, régimen={regime}, BTC RSI={btc_rsi:.0f})"
                await db.update("pattern_triggers",
                    {"status": "triggered", "triggered_at": _utc_now_iso(),
                     "trigger_detail": f"{detail} — NO EJECUTADO: {block_msg}"},
                    {"id": trigger_id})
                await db.insert("alerts", {
                    "level": "warn", "category": "pattern",
                    "title": f"[patrón] {trigger['pattern_name']} bloqueado por mercado · {symbol}",
                    "message": block_msg,
                    "metadata": {"trigger_id": trigger_id, "symbol": symbol, "href": f"/charts?symbol={symbol}"},
                })
                log.info("trigger_blocked_market_fear", symbol=symbol, fg=fg, regime=regime)
                return

        # B. Volume confirmation filter — require ≥1.5× avg volume for execution
        vol_ratio_val = last_volume / avg_vol if avg_vol > 0 else 1
        min_vol_ratio = 1.5  # Minimum volume to confirm conviction
        # Exempt RSI-based triggers from strict volume (they have their own confirmation)
        is_rsi_trigger = trigger_type.startswith("rsi_cross")
        if not is_rsi_trigger and vol_ratio_val < min_vol_ratio:
            block_msg = f"Volumen insuficiente: {vol_ratio_val:.1f}× (mínimo {min_vol_ratio}×)"
            await db.update("pattern_triggers",
                {"status": "triggered", "triggered_at": _utc_now_iso(),
                 "trigger_detail": f"{detail} — NO EJECUTADO: {block_msg}"},
                {"id": trigger_id})
            await db.insert("alerts", {
                "level": "info", "category": "pattern",
                "title": f"[patrón] {trigger['pattern_name']} sin volumen · {symbol}",
                "message": block_msg,
                "metadata": {"trigger_id": trigger_id, "symbol": symbol, "href": f"/charts?symbol={symbol}"},
            })
            log.info("trigger_blocked_low_volume", symbol=symbol, vol_ratio=round(vol_ratio_val, 1))
            return

        # C. Cooldown per symbol — no re-entry within 4 hours of a recent trade
        recent_trades = await db.rpc_or_select(
            "trades", ["symbol", "entry_at"],
            f"symbol=eq.{symbol}&entry_at=gt.{(now - pd.Timedelta(hours=4)).isoformat()}"
        ) if hasattr(db, 'rpc_or_select') else []
        # Fallback: direct SQL check
        if not recent_trades:
            try:
                from src.core.db import get_db
                _db = get_db()
                # Try a raw query approach
                import asyncpg
            except Exception:
                pass
            # Simple cooldown check via select with time filter
            try:
                all_recent = await db.select("trades", ["symbol", "entry_at"], {"symbol": symbol})
                cooldown_cutoff = (now - pd.Timedelta(hours=4))
                recent_trades = [
                    t for t in (all_recent or [])
                    if pd.to_datetime(t["entry_at"], utc=True).to_pydatetime() > cooldown_cutoff
                ]
            except Exception:
                recent_trades = []

        if recent_trades:
            block_msg = f"Cooldown activo: {len(recent_trades)} trade(s) en {symbol} en las últimas 4h"
            await db.update("pattern_triggers",
                {"status": "triggered", "triggered_at": _utc_now_iso(),
                 "trigger_detail": f"{detail} — NO EJECUTADO: {block_msg}"},
                {"id": trigger_id})
            await db.insert("alerts", {
                "level": "info", "category": "pattern",
                "title": f"[patrón] {trigger['pattern_name']} en cooldown · {symbol}",
                "message": block_msg,
                "metadata": {"trigger_id": trigger_id, "symbol": symbol, "href": f"/charts?symbol={symbol}"},
            })
            log.info("trigger_blocked_cooldown", symbol=symbol, recent_count=len(recent_trades))
            return

        # D. RSI Sobreventa requires extra confirmation in bear markets
        if trigger["pattern_name"] == "RSI Sobreventa" and features_rows:
            fg = int(features_rows[0].get("fear_greed", 50))
            if fg < 25:
                # In fear markets, RSI oversold bounces fail most of the time
                # Require volume confirmation AND RSI must bounce significantly
                rsi_now = _rsi(closes, 14)
                if rsi_now < 35:
                    block_msg = f"RSI Sobreventa en mercado bajista (F&G={fg}): RSI={rsi_now:.0f} no rebotó lo suficiente (mín 35)"
                    await db.update("pattern_triggers",
                        {"status": "triggered", "triggered_at": _utc_now_iso(),
                         "trigger_detail": f"{detail} — NO EJECUTADO: {block_msg}"},
                        {"id": trigger_id})
                    await db.insert("alerts", {
                        "level": "info", "category": "pattern",
                        "title": f"[patrón] RSI Sobreventa débil · {symbol}",
                        "message": block_msg,
                        "metadata": {"trigger_id": trigger_id, "symbol": symbol, "href": f"/charts?symbol={symbol}"},
                    })
                    log.info("trigger_blocked_weak_rsi_bounce", symbol=symbol, rsi=round(rsi_now, 1), fg=fg)
                    return

    except Exception as e:
        log.error("trigger_market_filter_error", error=str(e))
        # On filter error, default to NOT executing (conservative)
        return

    # Safety checks before executing
    try:
        # 1. Check open positions limit
        open_positions = await db.select("positions", ["symbol"], {"pool": pool})
        max_positions = 3  # hard limit
        if len(open_positions or []) >= max_positions:
            await db.update("pattern_triggers",
                {"status": "triggered", "triggered_at": _utc_now_iso(),
                 "trigger_detail": f"{detail} — NO EJECUTADO: {len(open_positions)} posiciones abiertas (máx {max_positions})"},
                {"id": trigger_id})
            await db.insert("alerts", {
                "level": "warn", "category": "pattern",
                "title": f"[patrón] {trigger['pattern_name']} confirmado pero bloqueado · {symbol}",
                "message": f"Ya hay {len(open_positions)} posiciones abiertas en {pool} (máx {max_positions})",
                "metadata": {"trigger_id": trigger_id, "symbol": symbol, "href": f"/charts?symbol={symbol}"},
            })
            log.info("trigger_blocked_max_positions", symbol=symbol, open=len(open_positions))
            return

        # 2. Check if already have position in this symbol
        existing = [p for p in (open_positions or []) if p["symbol"] == symbol]
        if existing:
            await db.update("pattern_triggers",
                {"status": "triggered", "triggered_at": _utc_now_iso(),
                 "trigger_detail": f"{detail} — NO EJECUTADO: ya hay posición abierta en {symbol}"},
                {"id": trigger_id})
            log.info("trigger_blocked_existing_position", symbol=symbol)
            return

        # 3. Check cash available
        cash_rows = await db.select("equity_snapshots", ["cash_usd"], {"pool": pool}, order_by="-ts", limit=1)
        cash = float(cash_rows[0]["cash_usd"]) if cash_rows else 0
        min_cash = 15.0
        if cash < min_cash:
            await db.update("pattern_triggers",
                {"status": "triggered", "triggered_at": _utc_now_iso(),
                 "trigger_detail": f"{detail} — NO EJECUTADO: cash insuficiente ${cash:.2f} < ${min_cash:.0f}"},
                {"id": trigger_id})
            log.info("trigger_blocked_no_cash", symbol=symbol, cash=cash)
            return
    except Exception as e:
        log.error("trigger_safety_check_failed", error=str(e))
        return

    # Crear decisión y ejecutar
    try:
        # Calcular ATR para stops
        atr_vals = []
        for i in range(1, min(15, len(candles_asc))):
            c = candles_asc[i]
            p = candles_asc[i - 1]
            tr = max(float(c["high"]) - float(c["low"]),
                     abs(float(c["high"]) - float(p["close"])),
                     abs(float(c["low"]) - float(p["close"])))
            atr_vals.append(tr)
        atr = np.mean(atr_vals) if atr_vals else last_close * 0.01

        stop_mult = float(trigger.get("stop_atr_mult", 2.0))
        target_mult = float(trigger.get("target_atr_mult", 4.0))
        stop = last_close - atr * stop_mult
        target = last_close + atr * target_mult
        max_capital = float(trigger.get("max_capital_usd", 25))

        # Sizing simple
        risk_per_unit = last_close - stop
        if risk_per_unit <= 0:
            risk_per_unit = last_close * 0.01
        size = min(max_capital / last_close, (max_capital * 0.02) / risk_per_unit)
        notional = size * last_close

        decision = {
            "symbol": symbol,
            "action": action,
            "score": 0,
            "pool": pool,
            "justification": f"[pattern trigger] {trigger['pattern_name']} · {detail}",
            "risks": [],
            "stop_price": stop,
            "target_price": target,
            "size_units": size,
            "notional_usd": notional,
            "entry_price": last_close,
            "status": "pending",
            "requires_confirmation": False,
        }

        inserted = await db.insert("decisions", decision)

        from src.execution.executor import execute_decision
        await execute_decision(inserted, pool)

        await db.update("pattern_triggers", {
            "status": "triggered",
            "triggered_at": _utc_now_iso(),
            "trigger_detail": detail,
            "decision_id": inserted.get("id"),
        }, {"id": trigger_id})

        await db.insert("alerts", {
            "level": "info",
            "category": "pattern",
            "title": f"[patrón] {trigger['pattern_name']} → {action} {symbol}",
            "message": f"{detail} · Notional ${notional:.2f} · Stop ${stop:.2f} · Target ${target:.2f}",
            "metadata": {"trigger_id": trigger_id, "symbol": symbol, "decision_id": inserted.get("id"),
                         "href": f"/charts?symbol={symbol}", "timeframe": trigger.get("timeframe", "1h")},
        })

        log.info("trigger_executed", id=trigger_id, symbol=symbol, action=action, notional=round(notional, 2))

    except Exception as e:
        log.error("trigger_execution_failed", id=trigger_id, error=str(e))
        await db.update("pattern_triggers",
            {"status": "triggered", "triggered_at": _utc_now_iso(),
             "trigger_detail": f"{detail} — EJECUCIÓN FALLÓ: {e}"},
            {"id": trigger_id})
        await db.insert("alerts", {
            "level": "warn",
            "category": "pattern",
            "title": f"[patrón] {trigger['pattern_name']} confirmado pero falló ejecución · {symbol}",
            "message": str(e),
            "metadata": {"trigger_id": trigger_id, "symbol": symbol},
        })

"""
Motor de una sesión de scalping (paper).

`tick()` se llama cada ~15 s. Es determinista dado (store, market, now):
no hay IA ni estado en memoria; todo el estado vive en scalper_sessions /
scalper_trades, así que sobrevive a reinicios del engine.

Cortes de sesión (stop_reason):
  time_expired · max_trades · loss_limit · consecutive_losses · profit_lock ·
  regime_deteriorated · flash_crash · kill_switch · manual
"""
from datetime import datetime, timedelta, timezone
import pandas as pd
import structlog
from src.execution import perp_sim
from src.scalper.indicators import merged_params, entry_signal, scalp_score, flash_crash, prepare, is_active_window, scalper_entry

log = structlog.get_logger()

MIN_NOTIONAL_USD = 10.0
STALE_REQUEST_MIN = 5
PROTECTIVE_STOPS = {"loss_limit", "consecutive_losses", "regime_deteriorated", "flash_crash", "kill_switch"}


def _dt(v) -> datetime | None:
    if v is None:
        return None
    return pd.to_datetime(v, utc=True).to_pydatetime()


def _trade_is_short(trade: dict) -> bool:
    """Lado del trade a partir del stop INICIAL (fijo desde la entrada).

    El stop vigente no sirve: tras breakeven el stop de un LONG queda por encima de la entrada
    (entry*(1+2c)) y el de un SHORT por debajo, y el lado se invertía (bug 2026-12-08: trades que iban
    ganando se cerraban como pérdida con el P&L del lado contrario)."""
    init = trade.get("initial_stop")
    ref = float(init) if init is not None else float(trade["stop_price"])
    return ref > float(trade["entry_price"])


def _is_perp(p: dict) -> bool:
    return p.get("venue", "spot") == "perp"


def _side_cost_pct(p: dict) -> float:
    """Costo por lado como fracción del nocional: spot = commission_per_side_pct; perp = taker perp + slippage."""
    if _is_perp(p):
        return perp_sim.side_cost_pct(float(p.get("perp_slippage_per_side", perp_sim.DEFAULT_SLIPPAGE)))
    return p["commission_per_side_pct"]


async def _funding_rate_now(symbol: str) -> float:
    """Tasa de funding vigente (endpoint público). 0.0 si no hay dato. SIMULADO: solo lectura."""
    try:
        from src.data.binance_derivatives import get_funding_rate
        fr = await get_funding_rate(symbol)
        return float(fr["funding_rate"]) if fr else 0.0
    except Exception as e:
        log.warning("perp_funding_rate_unavailable", error=str(e))
        return 0.0


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


async def tick(store, market, now: datetime | None = None, sess: dict | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    if sess is None:
        sess = await store.live_session()
    if not sess:
        return
    if sess["status"] == "requested":
        sess = await _activate(store, sess, now)
        if not sess:
            return
    await _run_active(store, market, sess, now)


async def _activate(store, sess: dict, now: datetime) -> dict | None:
    age_min = (now - _dt(sess["requested_at"])).total_seconds() / 60
    if age_min > STALE_REQUEST_MIN:
        await _reject(store, sess, now, "engine_offline",
                      f"El pedido quedó {age_min:.0f} min sin atender (engine apagado). No se inicia tarde.")
        return None
    if await store.kill_active():
        await _reject(store, sess, now, "kill_switch", "Kill switch activo: no se abren sesiones.")
        return None

    raw_cfg = await store.config() or {}
    cfg = merged_params(raw_cfg)
    pool = raw_cfg.get("capital_pool", "tactical")
    cash = await store.pool_cash(pool)

    # Compound mode: use % of pool cash instead of fixed amount
    capital_mode = cfg.get("capital_mode", "fixed")  # "fixed" | "percent"
    if capital_mode == "percent":
        capital_pct = float(cfg.get("capital_pct", 0.8))
        capital_max = float(cfg.get("capital_max_usd", 500))
        capital_min = float(cfg.get("capital_min_usd", 10))
        pool_capital = cash * capital_pct
        capital = min(pool_capital, capital_max, float(sess["max_capital_usd"]))
        capital = max(capital, capital_min) if cash >= capital_min else cash
        log.info("scalper_compound_capital", pool=pool, cash=round(cash, 2),
                 pct=capital_pct, computed=round(capital, 2))
    else:
        capital = min(float(sess["max_capital_usd"]), cash)

    if capital < MIN_NOTIONAL_USD:
        await _reject(store, sess, now, "insufficient_cash",
                      f"Cash disponible en {pool}: ${cash:.2f} (mínimo ${MIN_NOTIONAL_USD:.0f}).")
        return None

    cfg["capital_pool"] = pool
    _sp = sess.get("params") if isinstance(sess.get("params"), dict) else {}
    _venue = _sp.get("venue") or cfg.get("venue", "spot")
    _lev = _sp.get("leverage") if _sp.get("leverage") is not None else cfg.get("leverage", 1)
    if _venue not in ("spot", "perp"):
        await _reject(store, sess, now, "invalid_venue", f"venue inválido: {_venue!r} (spot|perp).")
        return None
    if _venue == "perp":
        try:
            perp_sim.validate_leverage(_lev)
        except (ValueError, TypeError) as e:
            await _reject(store, sess, now, "invalid_leverage", str(e))
            return None
    # Merge session-specific params (like timeframe) into config
    sess_params = sess.get("params") or {}
    if isinstance(sess_params, dict):
        for k, v in sess_params.items():
            if v is not None:
                cfg[k] = v
    upd = {
        "status": "active",
        "started_at": _iso(now),
        "ends_at": _iso(now + timedelta(minutes=int(sess["duration_min"]))),
        "capital_usd": capital,
        "params": cfg,
        "last_note": "sesión iniciada, buscando ruptura",
        "last_tick_at": _iso(now),
    }
    await store.update_session(sess["id"], upd)
    await store.insert_alert("info", "scalper", f"[scalper] Sesión {'AUTO ' if sess.get('auto') else ''}iniciada · {sess['symbol']}",
                             f"{sess['duration_min']} min · capital ${capital:.2f} · máx {sess['max_trades']} trades",
                             {"session_id": sess["id"], "symbol": sess["symbol"]})
    log.info("scalper_session_started", symbol=sess["symbol"], capital=capital)
    return {**sess, **upd}


async def _reject(store, sess: dict, now: datetime, reason: str, detail: str) -> None:
    await store.update_session(sess["id"], {
        "status": "rejected", "stop_reason": reason, "stop_detail": detail, "ended_at": _iso(now),
    })
    await store.insert_alert("warn", "scalper", f"[scalper] Sesión rechazada · {sess['symbol']}", detail,
                             {"session_id": sess["id"], "reason": reason})
    log.warning("scalper_session_rejected", reason=reason)


async def _run_active(store, market, sess: dict, now: datetime) -> None:
    p = merged_params(sess.get("params"))
    symbol = sess["symbol"]
    trade = await store.open_trade(sess["id"])

    # Timeframe: session can operate on 1m or 5m candles
    timeframe = p.get("timeframe", "1m")
    candle_limit = 360 if timeframe == "1m" else 200  # 6h of 1m or ~16h of 5m

    try:
        df = prepare(await market.fetch_candles(symbol, candle_limit, timeframe=timeframe))
        bid, ask = await market.fetch_quote(symbol)
    except Exception as e:  # sin datos no se decide nada; si expiró igual se cierra abajo
        log.error("scalper_market_fetch_failed", symbol=symbol, error=str(e))
        df, bid, ask = None, 0.0, 0.0

    have_data = df is not None and len(df) > 0 and bid > 0 and ask > 0
    if not have_data:
        log.warning("scalper_no_data", symbol=symbol)
    st = {  # estado mutable de la sesión para este tick
        "trades_count": int(sess["trades_count"]), "wins": int(sess["wins"]), "losses": int(sess["losses"]),
        "consecutive_losses": int(sess["consecutive_losses"]),
        "realized_pnl_usd": float(sess["realized_pnl_usd"]), "peak_pnl_usd": float(sess["peak_pnl_usd"]),
        "cooldown_until": sess.get("cooldown_until"), "low_score_streak": int(sess["low_score_streak"]),
        "last_score": sess.get("last_score"), "last_note": sess.get("last_note"),
    }
    capital = float(sess["capital_usd"])

    if not have_data:
        st["last_note"] = "sin datos de mercado — reintentando"

    # 1) Gestionar trade abierto
    if trade and have_data:
        trade = await _manage_trade(store, sess, trade, df, bid, p, st, now)

    # 2) Cortes de sesión
    reason, detail = None, ""
    unreal = 0.0
    if trade and have_data:
        trade_entry = float(trade["entry_price"])
        is_short_trade = _trade_is_short(trade)
        if is_short_trade:
            unreal = (trade_entry - bid) * float(trade["size_units"])
        else:
            unreal = (bid - trade_entry) * float(trade["size_units"])
    if sess.get("stop_requested"):
        reason, detail = "manual", "Detenida manualmente desde el portal."
    elif await store.kill_active():
        reason, detail = "kill_switch", "Kill switch activado durante la sesión."
    elif now >= _dt(sess["ends_at"]):
        # Time limit is a SOFT cap, not the primary exit
        # If there's an active trade or the score is still high, extend the session
        if trade:
            # Don't cut while in a trade — let it play out
            pass
        elif st.get("last_score") is not None and float(st["last_score"]) >= p.get("min_regime_score", 40):
            # Score still good — extend the session by 15 min
            new_end = now + timedelta(minutes=15)
            await store.update_session(sess["id"], {"ends_at": _iso(new_end)})
            sess["ends_at"] = _iso(new_end)
            st["last_note"] = f"sesión extendida: score {st['last_score']:.0f} aún activo"
            log.info("scalper_session_extended", symbol=symbol, score=st["last_score"],
                     new_end=_iso(new_end))
        else:
            reason, detail = "time_expired", "Tiempo cumplido y score bajo: oportunidad agotada."
    elif have_data and not p.get("allow_short", False) and (fc := flash_crash(df, p["flash_crash_pct"])) is not None:
        # Only kill session on flash crash if we CAN'T short — otherwise it's an opportunity
        reason, detail = "flash_crash", f"Caída de {fc * 100:.2f}% en 5 min: se sale (shorts no habilitados)."
    elif st["realized_pnl_usd"] + unreal <= -p["max_session_loss_pct"] * capital:
        reason = "loss_limit"
        detail = f"Pérdida de sesión ${st['realized_pnl_usd'] + unreal:.2f} alcanzó el límite ({p['max_session_loss_pct'] * 100:.1f}% del capital)."
    elif not trade:
        if st["consecutive_losses"] >= p["max_consecutive_losses"]:
            reason, detail = "consecutive_losses", f"{st['consecutive_losses']} pérdidas seguidas: el mercado no acompaña la estrategia."
        elif (st["peak_pnl_usd"] >= p["profit_lock_trigger_pct"] * capital
              and st["realized_pnl_usd"] <= st["peak_pnl_usd"] * (1 - p["profit_lock_giveback"])):
            reason, detail = "profit_lock", f"Se devolvió más del {p['profit_lock_giveback'] * 100:.0f}% de la ganancia pico (${st['peak_pnl_usd']:.2f}): se protege lo ganado."
        elif st["trades_count"] >= int(sess["max_trades"]):
            reason, detail = "max_trades", f"Se completaron los {sess['max_trades']} trades de la sesión."

    # 3) Régimen (solo en vela nueva y sin posición)
    if not reason and not trade and have_data:
        last_closed = df["ts"].iloc[-2].isoformat() if len(df) > 1 else ""
        if p.get("_regime_candle") != last_closed:
            score, _, note, _bias = scalp_score(df, p)
            st["last_score"] = score
            st["low_score_streak"] = st["low_score_streak"] + 1 if score < p["min_regime_score"] else 0
            p["_regime_candle"] = last_closed
            if st["low_score_streak"] >= p["regime_streak_to_stop"]:
                reason = "regime_deteriorated"
                detail = f"Scalp score {score:.0f} < {p['min_regime_score']} por {st['low_score_streak']} min seguidos{' (' + note + ')' if note else ''}: el mercado dejó de ser scalpeable."

    if reason:
        if trade:
            if have_data:
                await _close_trade(store, sess, trade, bid, "session_end", st, p, now,
                                   is_short=_trade_is_short(trade))
            elif reason in ("time_expired", "manual", "kill_switch"):
                # sin cotización: se cierra al último precio conocido para no dejar la posición huérfana
                px = float(trade.get("last_price") or trade["entry_price"])
                await _close_trade(store, sess, trade, px, "session_end", st, p, now,
                                   is_short=_trade_is_short(trade))
            else:
                return
        await _end_session(store, sess, st, reason, detail, now)
        return

    # 4) Entrada
    if not trade and have_data:
        try:
            st["last_note"] = await _maybe_enter(store, sess, df, bid, ask, p, st, capital, now)
        except Exception as e:
            log.error("scalper_entry_error", symbol=symbol, error=str(e), exc_info=True)
            st["last_note"] = f"error en entrada: {str(e)[:100]}"

    await store.update_session(sess["id"], {
        **{k: st[k] for k in ("trades_count", "wins", "losses", "consecutive_losses", "realized_pnl_usd",
                              "peak_pnl_usd", "cooldown_until", "low_score_streak", "last_score", "last_note")},
        "params": p, "last_tick_at": _iso(now),
    })


async def _maybe_enter(store, sess, df, bid, ask, p, st, capital, now) -> str:
    mins_left = (_dt(sess["ends_at"]) - now).total_seconds() / 60
    if mins_left < p["no_entry_last_min"]:
        return f"últimos {p['no_entry_last_min']} min: no se abren trades nuevos"
    cd = _dt(st["cooldown_until"])
    if cd and now < cd:
        return f"cooldown tras pérdida ({(cd - now).total_seconds():.0f}s)"

    # ── Global symbol cooldown: skip if this symbol lost recently across ANY session ──
    symbol = sess["symbol"]
    symbol_cooldown_min = p.get("symbol_cooldown_after_loss_min", 10)
    try:
        # store has no generic select(); the previous call raised AttributeError that was
        # swallowed below, so this cooldown never actually ran.
        last_trade = await store.db.select(
            "scalper_trades",
            ["pnl_usd", "closed_at"],
            {"symbol": symbol, "status": "closed"},
            order_by="-closed_at", limit=1,
        )
        if last_trade and float(last_trade[0].get("pnl_usd") or 0) < 0:
            last_closed = _dt(last_trade[0]["closed_at"])
            if last_closed:
                elapsed = (now - last_closed).total_seconds() / 60
                if elapsed < symbol_cooldown_min:
                    return f"cooldown global {symbol}: loss hace {elapsed:.0f}min (espera {symbol_cooldown_min}min)"
    except Exception as e:
        log.warning("symbol_cooldown_check_failed", symbol=symbol, error=str(e))

    # Filtro de ventana horaria
    active, window_reason = is_active_window(now.hour, p)
    if not active:
        return window_reason

    # Read fear & greed + compute bias direction for mode selection
    _fg = None
    _htf_trend = None  # higher timeframe trend from features (1h)
    try:
        from src.core.db import get_db
        _feat_rows = await get_db().select("features",
            ["fear_greed", "regime", "rsi", "price_above_sma200", "adx"],
            {"symbol": symbol}, order_by="-ts", limit=1)
        if _feat_rows:
            feat = _feat_rows[0]
            if feat.get("fear_greed") is not None:
                _fg = int(feat["fear_greed"])
            # Higher TF trend: use the 1h features to decide direction
            _regime = feat.get("regime", "neutral")
            _above_sma200 = feat.get("price_above_sma200", True)
            _htf_rsi = float(feat.get("rsi", 50) or 50)
            if _regime == "risk_off" and not _above_sma200:
                _htf_trend = "bearish"
            elif _above_sma200:
                # Price above SMA200 → bullish bias, block shorts
                # (even if regime is mixed/risk_off, the long-term trend is up)
                _htf_trend = "bullish"
            elif _regime == "risk_off":
                # Below SMA200 + risk_off → bearish
                _htf_trend = "bearish"
            else:
                _htf_trend = "neutral"
    except Exception:
        pass

    # Get bias direction: combine higher TF trend with 1m micro-trend
    _bias_dir = "neutral"
    try:
        _, _comps, _, _micro_bias = scalp_score(df, p)
        if _htf_trend == "bearish":
            # Higher TF says DOWN → only short, regardless of 1m
            _bias_dir = "short"
            log.debug("scalper_htf_override", symbol=symbol, htf="bearish", micro=_micro_bias)
        elif _htf_trend == "bullish":
            # Higher TF says UP → only long
            _bias_dir = "long"
            log.debug("scalper_htf_override", symbol=symbol, htf="bullish", micro=_micro_bias)
        else:
            # Neutral HTF → use 1m micro-bias
            _bias_dir = _micro_bias
    except Exception:
        pass

    # If scalp score is high (≥85), relax entry conditions
    _score = st.get("last_score")
    _high_confidence = _score is not None and float(_score) >= 85

    sig = scalper_entry(df, bid, ask, p, fear_greed=_fg, bias_direction=_bias_dir,
                        high_confidence=_high_confidence)
    if not sig.ok:
        return sig.reason
    if p.get("_last_entry_candle") == sig.candle_ts:
        return "ya se operó esta vela"

    # ── Multi-signal confirmation (require 2+ confirmations) ──
    is_short_sig = sig.detail and sig.detail.get("side") == "SHORT"
    confirmations = 1  # the entry signal itself counts as 1
    confirm_reasons = [sig.reason[:40]]
    try:
        import pandas as pd
        if len(df) >= 20:
            # 1. Volume confirmation: current vol > 1.3× avg
            vol_avg = float(df["volume"].iloc[-20:].mean())
            vol_now = float(df["volume"].iloc[-1])
            if vol_avg > 0 and vol_now / vol_avg >= 1.3:
                confirmations += 1
                confirm_reasons.append(f"vol {vol_now/vol_avg:.1f}×")

            # 2. RSI confirmation: favorable zone
            delta = df["close"].diff()
            gain = delta.clip(lower=0).rolling(14).mean()
            loss = (-delta.clip(upper=0)).rolling(14).mean()
            rs = gain / loss.replace(0, 1e-10)
            rsi_series = 100 - (100 / (1 + rs))
            rsi_val = rsi_series.iloc[-1] if not rsi_series.empty else None
            if rsi_val is not None and not pd.isna(rsi_val):
                rsi = float(rsi_val)
                if not is_short_sig and 25 <= rsi <= 50:
                    confirmations += 1
                    confirm_reasons.append(f"rsi {rsi:.0f}")
                elif is_short_sig and 50 <= rsi <= 75:
                    confirmations += 1
                    confirm_reasons.append(f"rsi {rsi:.0f}")

            # 3. MACD histogram aligned with direction
            ema12 = df["close"].ewm(span=12).mean()
            ema26 = df["close"].ewm(span=26).mean()
            macd_line = ema12 - ema26
            macd_signal_line = macd_line.ewm(span=9).mean()
            macd_hist = float((macd_line - macd_signal_line).iloc[-1])
            if (not is_short_sig and macd_hist > 0) or (is_short_sig and macd_hist < 0):
                confirmations += 1
                confirm_reasons.append(f"macd {'+'if macd_hist>0 else ''}{macd_hist:.4f}")
    except Exception:
        pass

    # 4. Candle pattern confirmation (hammer, engulfing, pin bar, etc.)
    try:
        from src.patterns.candle_watcher import scan_candles
        candle_dicts = df.tail(30).reset_index().to_dict("records")
        atr_val = float(df["close"].diff().abs().rolling(14).mean().iloc[-1]) if len(df) >= 15 else 0
        candle_signals = scan_candles(candle_dicts, atr_val, symbol, "1m")
        # Check if any candle pattern aligns with our direction
        for cs in candle_signals:
            if cs.confidence >= 60:
                if (not is_short_sig and cs.bias == "bullish") or (is_short_sig and cs.bias == "bearish"):
                    confirmations += 1
                    confirm_reasons.append(f"candle:{cs.pattern}({cs.confidence}%)")
                    break  # one candle confirmation is enough
    except Exception:
        pass

    min_confirmations = int(p.get("min_confirmations", 2))
    if confirmations < min_confirmations:
        return f"solo {confirmations}/{min_confirmations} confirmaciones: {', '.join(confirm_reasons)}"

    log.info("scalper_confirmed", symbol=symbol, confirmations=confirmations,
             reasons=confirm_reasons)

    # ── Order Flow confirmation ──
    # Consulta el order book y datos de derivados para confirmar la señal
    is_short = sig.detail and sig.detail.get("side") == "SHORT"
    direction = "short" if is_short else "long"
    try:
        from src.scalper.orderflow import analyze_orderbook
        ob = await store.db.rpc_or_select("", "") if False else None  # placeholder
        # Fetch orderbook from market
        ob_data = await _fetch_orderbook_safe(store, sess["symbol"])
        if ob_data:
            of_signal = analyze_orderbook(ob_data, direction=direction, price=bid)
            if not of_signal.confirms and of_signal.strength < 0.3:
                log.info("scalper_orderflow_reject", symbol=sess["symbol"],
                         direction=direction, strength=of_signal.strength,
                         details=of_signal.details)
                return f"orderflow no confirma ({of_signal.details})"
            log.info("scalper_orderflow_confirm", symbol=sess["symbol"],
                     direction=direction, strength=round(of_signal.strength, 2),
                     imbalance=round(of_signal.imbalance, 2))
    except Exception as e:
        log.debug("scalper_orderflow_skip", error=str(e))
        # Orderflow es confirmación, no bloqueo — si falla, seguimos

    # ── Market pulse (derivados) — solo para pares grandes ──
    try:
        major_pairs = {"BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT"}
        if sess["symbol"] in major_pairs:
            from src.data.binance_derivatives import get_market_pulse
            pulse = await get_market_pulse(sess["symbol"])
            if pulse["strength"] >= 40:
                pulse_agrees = (pulse["bias"] == "bullish" and not is_short) or \
                               (pulse["bias"] == "bearish" and is_short)
                if not pulse_agrees:
                    log.info("scalper_pulse_disagrees", symbol=sess["symbol"],
                             pulse_bias=pulse["bias"], signal_direction=direction,
                             strength=pulse["strength"])
                    return f"derivados en contra: {pulse['details']}"
                log.info("scalper_pulse_confirms", symbol=sess["symbol"],
                         bias=pulse["bias"], strength=pulse["strength"])
    except Exception as e:
        log.debug("scalper_pulse_skip", error=str(e))

    notional = capital + min(st["realized_pnl_usd"], 0.0)  # las pérdidas achican el tamaño; las ganancias no lo agrandan
    if notional < MIN_NOTIONAL_USD:
        return "capital remanente por debajo del mínimo"
    if _is_perp(p):
        notional *= perp_sim.validate_leverage(p.get("leverage", 1))  # capital = margen; nocional = margen * leverage
    size = notional / sig.entry
    await store.insert_trade({
        "session_id": sess["id"], "symbol": sess["symbol"], "status": "open", "size_units": size,
        "entry_price": sig.entry, "initial_stop": sig.stop, "stop_price": sig.stop, "target_price": sig.target,
        "high_water": sig.entry, "last_price": bid, "opened_at": _iso(now), "entry_reason": sig.reason,
    })
    p["_last_entry_candle"] = sig.candle_ts
    st["trades_count"] += 1
    log.info("scalper_entry", symbol=sess["symbol"], entry=sig.entry, stop=sig.stop, target=sig.target,
             direction=direction)
    return f"EN POSICIÓN · {sig.reason}"


async def _fetch_orderbook_safe(store, symbol: str) -> dict | None:
    """Fetch orderbook sin romper si no hay conexión."""
    try:
        from src.data.market_crypto import CryptoMarketData
        md = CryptoMarketData()
        try:
            return await md.fetch_orderbook(symbol, limit=10)
        finally:
            await md.close()
    except Exception:
        return None


async def _manage_trade(store, sess, trade, df, bid, p, st, now) -> dict | None:
    entry = float(trade["entry_price"])
    stop = float(trade["stop_price"])
    target = float(trade["target_price"])
    opened = _dt(trade["opened_at"])
    be_moved = bool(trade["breakeven_moved"])

    is_short = _trade_is_short(trade)  # lado fijo: stop INICIAL arriba de la entrada = SHORT
    r = abs(entry - float(trade["initial_stop"]))  # always positive

    def stop_label() -> str:
        init_stop = float(trade["initial_stop"])
        if is_short:
            if stop >= init_stop - 1e-12:
                return "stop"
            return "trailing_stop" if stop < entry * (1 - 2 * _side_cost_pct(p)) - 1e-12 else "breakeven_stop"
        else:
            if stop <= init_stop + 1e-12:
                return "stop"
            return "trailing_stop" if stop > entry * (1 + 2 * _side_cost_pct(p)) + 1e-12 else "breakeven_stop"

    after = df[df["ts"] >= pd.Timestamp(opened).ceil("min")]
    # Con el stop ya movido (breakeven/trailing) no se compara contra mínimos/máximos ANTERIORES al
    # movimiento (cerraba al instante por una mecha previa). Sin registro de cuándo se movió, se usa solo
    # la cotización del tick (cada ~15 s), como haría un stop vigilado en vivo.
    init_stop = float(trade["initial_stop"])
    stop_moved = abs(stop - init_stop) > 1e-12
    stop_bars = after.iloc[0:0] if stop_moved else after

    if _is_perp(p):
        # Liquidación (margen aislado), mismo lugar que el stop. Si el stop está del lado seguro de la
        # liquidación, el stop dispara primero; si el precio ya cruzó la liquidación (gap) se liquida.
        liq = perp_sim.liquidation_price("SHORT" if is_short else "LONG", entry, p.get("leverage", 1))
        if is_short:
            hit = bid >= liq or (len(after) and float(after["high"].max()) >= liq)
            if hit and (stop >= liq or bid >= liq):
                return await _close_trade(store, sess, trade, liq, "liquidation", st, p, now, is_short=True)
        else:
            hit = bid <= liq or (len(after) and float(after["low"].min()) <= liq)
            if hit and (stop <= liq or bid <= liq):
                return await _close_trade(store, sess, trade, liq, "liquidation", st, p, now)

    if is_short:
        # SHORT: lose when price goes UP (bid >= stop), win when price goes DOWN (bid <= target)
        if len(stop_bars) and float(stop_bars["high"].max()) >= stop:
            return await _close_trade(store, sess, trade, stop, stop_label(), st, p, now, is_short=True)
        if bid >= stop:
            return await _close_trade(store, sess, trade, bid, stop_label(), st, p, now, is_short=True)
        if bid <= target or (len(after) and float(after["low"].min()) <= target):
            return await _close_trade(store, sess, trade, target, "target", st, p, now, is_short=True)

        # Track low water (best price for short = lowest)
        lw = min(float(trade.get("high_water", entry)), bid, float(after["low"].min()) if len(after) else bid)
        if not be_moved and entry - lw >= p["breakeven_at_r"] * r:
            stop = min(stop, entry * (1 - 2 * _side_cost_pct(p)))
            be_moved = True
        if entry - lw >= p["trail_at_r"] * r:
            stop = min(stop, lw + r)

        held_min = (now - opened).total_seconds() / 60
        if held_min >= p["time_stop_min"] and bid > entry - p["time_stop_min_r"] * r:
            return await _close_trade(store, sess, trade, bid, "time_stop", st, p, now, is_short=True)

        upd = {"stop_price": stop, "high_water": lw, "last_price": bid, "breakeven_moved": be_moved}
        await store.update_trade(trade["id"], upd)
        st["last_note"] = f"SHORT · stop {stop:.6g} · target {target:.6g}"
        return {**trade, **upd}

    else:
        # LONG (original logic)
        if len(stop_bars) and float(stop_bars["low"].min()) <= stop:
            return await _close_trade(store, sess, trade, stop if bid >= stop else bid, stop_label(), st, p, now)
        if bid <= stop:
            return await _close_trade(store, sess, trade, bid, stop_label(), st, p, now)
        if bid >= target or (len(after) and float(after["high"].max()) >= target):
            return await _close_trade(store, sess, trade, target, "target", st, p, now)

        hw = max(float(trade["high_water"]), bid, float(after["high"].max()) if len(after) else bid)
        if not be_moved and hw >= entry + p["breakeven_at_r"] * r:
            stop = max(stop, entry * (1 + 2 * _side_cost_pct(p)))
            be_moved = True
        if hw >= entry + p["trail_at_r"] * r:
            stop = max(stop, hw - r)

    held_min = (now - opened).total_seconds() / 60
    if held_min >= p["time_stop_min"] and bid < entry + p["time_stop_min_r"] * r:
        return await _close_trade(store, sess, trade, bid, "time_stop", st, p, now)

    upd = {"stop_price": stop, "high_water": hw, "last_price": bid, "breakeven_moved": be_moved}
    await store.update_trade(trade["id"], upd)
    st["last_note"] = f"EN POSICIÓN · stop {stop:.6g} · target {target:.6g}"
    return {**trade, **upd}


async def _close_trade(store, sess, trade, exit_price, reason, st, p, now, is_short: bool = False) -> None:
    entry = float(trade["entry_price"])
    size = float(trade["size_units"])
    commission = _side_cost_pct(p) * size * (entry + exit_price)
    opened = _dt(trade["opened_at"])
    funding = 0.0
    if _is_perp(p):
        # Funding: tasa vigente AL CIERRE aplicada a cada liquidación 00/08/16 UTC cruzada (aproximación:
        # no se guarda el histórico de tasas; con tasas cambiantes el error es de orden |Δrate|*nocional).
        n_ev = len(perp_sim.funding_events_between(opened, now))
        if n_ev:
            rate = await _funding_rate_now(trade["symbol"])
            funding = n_ev * perp_sim.funding_payment("SHORT" if is_short else "LONG", size * exit_price, rate)
    if is_short:
        pnl = (entry - exit_price) * size - commission - funding  # SHORT: profit when price drops
        pnl_pct = (entry - exit_price) / entry
    else:
        pnl = (exit_price - entry) * size - commission - funding  # LONG: profit when price rises
        pnl_pct = (exit_price - entry) / entry

    await store.update_trade(trade["id"], {
        "status": "closed", "closed_at": _iso(now), "exit_price": exit_price, "exit_reason": reason,
        "pnl_usd": pnl, "pnl_pct": pnl_pct, "commission_usd": commission, "last_price": exit_price,
    })
    ledger_row = await store.insert_ledger_trade({
        "symbol": trade["symbol"], "side": "SHORT" if is_short else "LONG", "size_units": size, "entry_price": entry,
        "exit_price": exit_price, "entry_at": trade["opened_at"], "exit_at": _iso(now),
        "pnl_usd": pnl, "pnl_pct": pnl_pct, "commission_usd": commission, "exit_reason": reason,
        "hold_hours": (now - opened).total_seconds() / 3600,
        "pool": p.get("capital_pool", "tactical"), "strategy_name": sess.get("strategy") or "scalper_momentum_1m",
    })

    st["realized_pnl_usd"] += pnl
    st["peak_pnl_usd"] = max(st["peak_pnl_usd"], st["realized_pnl_usd"])
    if pnl > 0:
        st["wins"] += 1
        st["consecutive_losses"] = 0
    else:
        st["losses"] += 1
        st["consecutive_losses"] += 1
        st["cooldown_until"] = _iso(now + timedelta(minutes=p["cooldown_after_loss_min"]))
    st["last_note"] = f"último trade: {reason} ${pnl:+.2f}"
    log.info("scalper_exit", symbol=trade["symbol"], reason=reason, pnl=round(pnl, 4))

    # ── Post-trade analysis + deep postmortem (auto-learning) ──
    try:
        from src.core.db import get_db
        _db = get_db()
        trade_data = {
            **trade,
            "exit_price": exit_price, "exit_reason": reason,
            "pnl_usd": pnl, "pnl_pct": pnl_pct,
            "closed_at": _iso(now), "pool": p.get("capital_pool", "scalper"),
        }
        # Quick classification
        from src.learning.trade_analyzer import analyze_trade
        await analyze_trade(_db, trade_data)
        # Deep postmortem: find optimal entry, missed signals, lessons.
        # trade_id = fila del ledger: el índice único de trade_postmortems absorbe carreras con el barrido.
        from src.learning.postmortem import run_postmortem
        ledger_id = ledger_row.get("id") if isinstance(ledger_row, dict) else None
        await run_postmortem(_db, {**trade_data, "trade_id": str(ledger_id) if ledger_id else None})
    except Exception as e:
        log.warning("post_trade_analysis_failed", error=str(e))

    return None


async def _end_session(store, sess, st, reason, detail, now) -> None:
    status = "completed" if reason in ("time_expired", "max_trades") else "stopped"
    await store.update_session(sess["id"], {
        **{k: st[k] for k in ("trades_count", "wins", "losses", "consecutive_losses", "realized_pnl_usd",
                              "peak_pnl_usd", "low_score_streak", "last_score")},
        "status": status, "stop_reason": reason, "stop_detail": detail, "ended_at": _iso(now),
        "last_tick_at": _iso(now), "last_note": detail,
    })
    level = "warn" if reason in PROTECTIVE_STOPS else "info"
    await store.insert_alert(
        level, "scalper", f"[scalper] Sesión finalizada · {sess['symbol']} · {reason}",
        f"PnL ${st['realized_pnl_usd']:+.2f} · {st['trades_count']} trades ({st['wins']}W/{st['losses']}L) · {detail}",
        {"session_id": sess["id"], "reason": reason, "pnl_usd": st["realized_pnl_usd"]},
    )
    log.info("scalper_session_ended", reason=reason, pnl=round(st["realized_pnl_usd"], 4))
    # Savings: la transferencia del 40 % de cada ganancia la hace solo portfolio/savings.py (job de reconciliación).

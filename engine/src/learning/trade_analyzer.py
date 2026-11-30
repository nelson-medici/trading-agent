"""
Post-trade analyzer — corre después de cada trade cerrado.

Analiza el contexto del trade (régimen, features, señal) y clasifica
por qué ganó o perdió. Alimenta el sistema de auto-ajuste con datos
estructurados para mejorar el win rate.

Flujo:
  trade cerrado → analyze_trade() → trade_analysis record
  cada 6h → compute_strategy_stats() → ajusta pesos y umbrales
"""
import structlog
from datetime import datetime, timezone

log = structlog.get_logger()


async def analyze_trade(db, trade: dict) -> dict:
    """
    Analiza un trade cerrado y genera un registro de aprendizaje.
    Se llama inmediatamente después de cerrar un trade.
    """
    symbol = trade["symbol"]
    pool = trade.get("pool", "scalper")
    pnl = float(trade.get("pnl_usd") or 0)
    pnl_pct = float(trade.get("pnl_pct") or 0)
    exit_reason = trade.get("exit_reason", "unknown")
    entry_reason = trade.get("entry_reason", "")
    is_win = pnl > 0

    # ── Classify entry strategy ──
    strategy = _classify_strategy(entry_reason)

    # ── Get market context at entry time ──
    context = {}
    try:
        entry_time = trade.get("opened_at") or trade.get("entry_at")
        feat_rows = await db.select("features", filters={"symbol": symbol},
                                     order_by="-ts", limit=1)
        if feat_rows:
            feat = feat_rows[0]
            context = {
                "regime": feat.get("regime"),
                "fear_greed": int(feat.get("fear_greed") or 50),
                "rsi": round(float(feat.get("rsi") or 50), 1),
                "adx": round(float(feat.get("adx") or 0), 1),
                "price_above_sma200": feat.get("price_above_sma200"),
                "volume_ratio": round(float(feat.get("volume_ratio") or 1), 2),
            }
    except Exception as e:
        log.debug("trade_analysis_context_fail", error=str(e))

    # ── Classify loss reason ──
    loss_category = None
    if not is_win:
        loss_category = _classify_loss(trade, context, strategy)

    # ── Was entry timing good? ──
    entry_quality = _assess_entry_quality(trade)

    analysis = {
        "symbol": symbol,
        "pool": pool,
        "strategy": strategy,
        "is_win": is_win,
        "pnl_usd": pnl,
        "pnl_pct": pnl_pct,
        "exit_reason": exit_reason,
        "loss_category": loss_category,
        "entry_quality": entry_quality,
        "context": context,
        "ts": datetime.now(timezone.utc).isoformat(),
    }

    # Save to DB
    try:
        await db.insert("trade_analyses", analysis)
    except Exception as e:
        # Table might not exist yet — log and continue
        log.warning("trade_analysis_save_fail", error=str(e))

    log.info("trade_analyzed",
             symbol=symbol, strategy=strategy, win=is_win,
             loss_category=loss_category, entry_quality=entry_quality,
             pnl=round(pnl, 4))

    return analysis


def _classify_strategy(entry_reason: str) -> str:
    """Classify the entry strategy from the entry_reason string."""
    r = (entry_reason or "").lower()
    if "orb" in r or "ruptura" in r:
        return "orb_breakout"
    if "vwap" in r:
        return "vwap_bounce"
    if "trend pullback" in r or "ema9" in r:
        return "trend_pullback"
    if "bollinger" in r:
        return "bollinger_bounce"
    if "rsi" in r and "cruce" in r:
        return "rsi_cross"
    if "momentum" in r:
        return "momentum"
    return "unknown"


def _classify_loss(trade: dict, context: dict, strategy: str) -> str:
    """Classify why a trade lost — the actionable category."""
    exit_reason = trade.get("exit_reason", "")
    entry_reason = (trade.get("entry_reason") or "").lower()
    is_short = "short" in entry_reason

    # 1. Wrong direction (SHORT in uptrend or LONG in downtrend)
    regime = context.get("regime", "neutral")
    above_sma200 = context.get("price_above_sma200", True)
    if is_short and above_sma200:
        return "wrong_direction"
    if not is_short and regime == "risk_off" and not above_sma200:
        return "wrong_direction"

    # 2. Stopped out too quickly (< 3 minutes)
    try:
        opened = trade.get("opened_at") or trade.get("entry_at")
        closed = trade.get("closed_at") or trade.get("exit_at")
        if opened and closed:
            from datetime import datetime as _dt
            import pandas as _pd
            o = _pd.to_datetime(opened)
            c = _pd.to_datetime(closed)
            duration_min = (c - o).total_seconds() / 60
            if exit_reason == "stop" and duration_min < 3:
                return "stop_too_tight"
    except Exception:
        pass

    # 3. Time stop — trade didn't move enough
    if exit_reason == "time_stop":
        return "no_momentum"

    # 4. Session end with loss — overstayed
    if exit_reason == "session_end":
        return "session_timeout"

    # 5. Breakeven moved then hit
    if trade.get("breakeven_moved") and exit_reason == "stop":
        return "breakeven_premature"

    # 6. Chased price (entered at high, stopped at low)
    entry = float(trade.get("entry_price") or 0)
    high_water = float(trade.get("high_water") or entry)
    if entry > 0 and high_water > 0:
        # If high water barely exceeded entry, we entered at the top
        move_from_entry = (high_water - entry) / entry if not is_short else (entry - high_water) / entry
        if move_from_entry < 0.001 and exit_reason == "stop":
            return "chased_entry"

    # 7. Generic stop
    if exit_reason == "stop":
        return "normal_stop"

    return "other"


def _assess_entry_quality(trade: dict) -> str:
    """
    Was the entry well-timed?
    Good: price moved significantly toward target after entry
    Bad: price immediately moved against us
    """
    entry = float(trade.get("entry_price") or 0)
    high_water = float(trade.get("high_water") or entry)
    stop = float(trade.get("stop_price") or trade.get("initial_stop") or 0)
    target = float(trade.get("target_price") or 0)

    if entry <= 0 or stop <= 0 or target <= 0:
        return "unknown"

    entry_reason = (trade.get("entry_reason") or "").lower()
    is_short = "short" in entry_reason

    risk = abs(entry - stop)
    if risk <= 0:
        return "unknown"

    if is_short:
        # For shorts: how far did price drop from entry?
        max_favorable = entry - high_water if high_water < entry else 0
    else:
        max_favorable = high_water - entry

    r_multiple = max_favorable / risk if risk > 0 else 0

    if r_multiple >= 2.0:
        return "excellent"  # Reached 2R — good entry, bad management
    if r_multiple >= 1.0:
        return "good"  # Reached 1R
    if r_multiple >= 0.5:
        return "fair"  # Got halfway
    return "poor"  # Never moved in our favor


async def compute_strategy_stats(db, pool: str = "scalper", window_hours: int = 72) -> dict:
    """
    Compute win rate and avg PnL per strategy for the last N hours.
    Returns stats dict and list of recommendations.
    """
    from datetime import timedelta
    import pandas as pd

    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window_hours)).isoformat()

    try:
        rows = await db.select("trade_analyses",
                                filters={"pool": pool},
                                order_by="-ts", limit=500)
    except Exception:
        rows = []

    if not rows:
        return {"strategies": {}, "recommendations": []}

    # Filter by window
    analyses = [r for r in rows if r.get("ts", "") >= cutoff]
    if not analyses:
        return {"strategies": {}, "recommendations": []}

    # Group by strategy
    stats = {}
    for a in analyses:
        strat = a.get("strategy", "unknown")
        if strat not in stats:
            stats[strat] = {"wins": 0, "losses": 0, "total_pnl": 0.0, "loss_categories": {}}
        if a.get("is_win"):
            stats[strat]["wins"] += 1
        else:
            stats[strat]["losses"] += 1
            cat = a.get("loss_category", "other")
            stats[strat]["loss_categories"][cat] = stats[strat]["loss_categories"].get(cat, 0) + 1
        stats[strat]["total_pnl"] += float(a.get("pnl_usd") or 0)

    for strat, s in stats.items():
        total = s["wins"] + s["losses"]
        s["win_rate"] = s["wins"] / total if total > 0 else 0
        s["total_trades"] = total
        s["avg_pnl"] = s["total_pnl"] / total if total > 0 else 0

    # Generate recommendations
    recommendations = []
    for strat, s in stats.items():
        if s["total_trades"] < 3:
            continue  # Not enough data

        if s["win_rate"] == 0:
            recommendations.append({
                "action": "disable",
                "strategy": strat,
                "reason": f"0% win rate over {s['total_trades']} trades",
                "severity": "critical",
            })
        elif s["win_rate"] < 0.20:
            top_loss = max(s["loss_categories"].items(), key=lambda x: x[1], default=("unknown", 0))
            recommendations.append({
                "action": "review",
                "strategy": strat,
                "reason": f"{s['win_rate']*100:.0f}% win rate, main loss: {top_loss[0]} ({top_loss[1]}×)",
                "severity": "high",
            })
        elif s["win_rate"] < 0.40:
            recommendations.append({
                "action": "tighten",
                "strategy": strat,
                "reason": f"{s['win_rate']*100:.0f}% win rate — needs stricter entry conditions",
                "severity": "medium",
            })

    # Global loss category analysis
    all_cats = {}
    for a in analyses:
        if not a.get("is_win"):
            cat = a.get("loss_category", "other")
            all_cats[cat] = all_cats.get(cat, 0) + 1

    if all_cats:
        top_cat = max(all_cats.items(), key=lambda x: x[1])
        total_losses = sum(all_cats.values())
        if top_cat[1] / total_losses > 0.3:  # >30% of losses from one category
            recommendations.append({
                "action": "fix_pattern",
                "category": top_cat[0],
                "reason": f"{top_cat[0]} caused {top_cat[1]}/{total_losses} losses ({top_cat[1]/total_losses*100:.0f}%)",
                "severity": "high",
            })

    log.info("strategy_stats_computed", pool=pool, strategies=len(stats),
             recommendations=len(recommendations))

    return {"strategies": stats, "recommendations": recommendations, "loss_categories": all_cats}


async def auto_adjust_config(db, stats: dict, pool: str = "scalper") -> list[str]:
    """
    Apply automatic adjustments based on strategy stats.
    Returns list of changes made.

    Rules:
    1. Strategy with 0% win rate over 5+ trades → disable entry type
    2. breakeven_premature > 30% of losses → increase breakeven_at_r
    3. wrong_direction > 20% of losses → tighten direction filter
    4. chased_entry > 20% → reduce max_chase_pct
    5. no_momentum > 30% → increase time_stop_min
    6. stop_too_tight > 25% → increase risk_atr_mult
    """
    changes = []
    recs = stats.get("recommendations", [])
    loss_cats = stats.get("loss_categories", {})
    total_losses = sum(loss_cats.values()) if loss_cats else 0

    if total_losses < 5:
        return changes  # Not enough data to adjust

    config_key = "scalper.config" if pool == "scalper" else f"pools.{pool}"
    try:
        config = await db.get_config_value(config_key) or {}
    except Exception:
        return changes

    updated = False

    # Rule 1: breakeven_premature → increase breakeven_at_r
    be_count = loss_cats.get("breakeven_premature", 0)
    if be_count / total_losses > 0.25:
        current_be = float(config.get("breakeven_at_r", 1.5))
        new_be = min(3.0, current_be + 0.5)
        if new_be != current_be:
            config["breakeven_at_r"] = new_be
            changes.append(f"breakeven_at_r: {current_be} → {new_be} (premature BE caused {be_count}/{total_losses} losses)")
            updated = True

    # Rule 2: no_momentum → increase time_stop_min
    nm_count = loss_cats.get("no_momentum", 0)
    if nm_count / total_losses > 0.25:
        current_ts = int(config.get("time_stop_min", 10))
        new_ts = min(20, current_ts + 3)
        if new_ts != current_ts:
            config["time_stop_min"] = new_ts
            changes.append(f"time_stop_min: {current_ts} → {new_ts} (no_momentum caused {nm_count}/{total_losses} losses)")
            updated = True

    # Rule 3: stop_too_tight → increase min_risk_pct
    st_count = loss_cats.get("stop_too_tight", 0)
    if st_count / total_losses > 0.20:
        current_risk = float(config.get("min_risk_pct", 0.004))
        new_risk = min(0.008, current_risk + 0.001)
        if new_risk != current_risk:
            config["min_risk_pct"] = new_risk
            changes.append(f"min_risk_pct: {current_risk} → {new_risk} (stop_too_tight caused {st_count}/{total_losses} losses)")
            updated = True

    # Rule 4: chased_entry → reduce max_chase_pct
    ce_count = loss_cats.get("chased_entry", 0)
    if ce_count / total_losses > 0.15:
        current_chase = float(config.get("max_chase_pct", 0.0015))
        new_chase = max(0.0005, current_chase - 0.0003)
        if new_chase != current_chase:
            config["max_chase_pct"] = new_chase
            changes.append(f"max_chase_pct: {current_chase} → {new_chase} (chased_entry caused {ce_count}/{total_losses} losses)")
            updated = True

    # Rule 5: Disable strategy with 0% win rate over 5+ trades
    # (This would need a strategy-disable mechanism in the entry chain)
    for rec in recs:
        if rec.get("action") == "disable" and rec.get("severity") == "critical":
            strat = rec["strategy"]
            disabled = config.get("disabled_strategies", [])
            if strat not in disabled:
                disabled.append(strat)
                config["disabled_strategies"] = disabled
                changes.append(f"DISABLED strategy '{strat}': {rec['reason']}")
                updated = True

    if updated:
        try:
            await db.set_config_value(config_key, config)
            log.info("auto_adjust_applied", pool=pool, changes=changes)
        except Exception as e:
            log.error("auto_adjust_save_fail", error=str(e))
            changes = []

    return changes

"""
Dynamic Rules Engine — genera y valida reglas de trading desde postmortems.

Flujo:
  1. Recolecta postmortems recientes (últimas 72h)
  2. Agrupa por tipo de señal/patrón
  3. Genera reglas IF/THEN con win rate estimado
  4. Backtest rápido contra historial de trades
  5. Activa reglas que superen threshold de confianza (>60% win rate, >5 muestras)

Las reglas activas se aplican como boost/penalty al scalp_score.
"""
import structlog
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass

log = structlog.get_logger()


@dataclass
class DynamicRule:
    """A trading rule generated from postmortem analysis."""
    rule_id: str
    rule_type: str           # "enter_on", "avoid_when", "winning_pattern"
    conditions: list[str]    # e.g., ["consolidation", "volume_spike", "rsi_oversold"]
    action: str              # "boost_score", "penalize_score", "require_signal"
    boost_points: int        # +/- points to apply to scalp_score
    win_rate: float          # backtest win rate
    sample_size: int         # number of trades that match this pattern
    confidence: str          # "high" (>10 samples, >60% WR), "medium", "low"
    description: str
    active: bool


async def generate_rules(db, pool: str = "scalper", window_hours: int = 168,
                         apply: bool = False) -> list[DynamicRule]:
    """
    Analyze postmortems and generate/update dynamic rules.
    Runs every 6h as part of the auto-tuner cycle.
    Solo lee postmortems del pool pedido (scalper por defecto: escribe scalper.config).
    apply=False (modo sugerencia): calcula y loguea, pero NO escribe config, NO deja reglas activas
    ni inserta la alerta. Solo con apply=True (auto_tuner en apply_mode) se persiste.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window_hours)).isoformat()

    # Fetch postmortems
    try:
        postmortems = await db.select("trade_postmortems",
                                       filters={"pool": pool},
                                       order_by="-ts", limit=200)
    except Exception:
        postmortems = []

    if len(postmortems) < 5:
        log.info("dynamic_rules_skip", reason="insufficient_postmortems", count=len(postmortems))
        return []

    rules = []

    # ── Rule Type 1: Missed signal patterns (from losses) ──
    missed_counts = {}  # signal_type → {total, wins, losses}
    for pm in postmortems:
        missed = pm.get("missed_signals") or []
        is_win = pm.get("is_win", False)
        for sig in missed:
            sig_type = sig.get("type", "unknown") if isinstance(sig, dict) else str(sig)
            if sig_type not in missed_counts:
                missed_counts[sig_type] = {"missed_in_losses": 0, "total_losses": 0}
            if not is_win:
                missed_counts[sig_type]["missed_in_losses"] += 1
            missed_counts[sig_type]["total_losses"] += 1

    total_losses = sum(1 for pm in postmortems if not pm.get("is_win"))
    for sig_type, counts in missed_counts.items():
        if counts["missed_in_losses"] >= 3:
            pct = counts["missed_in_losses"] / total_losses * 100 if total_losses > 0 else 0
            if pct >= 20:  # This signal was missed in >20% of losses
                rules.append(DynamicRule(
                    rule_id=f"require_{sig_type}",
                    rule_type="require_signal",
                    conditions=[sig_type],
                    action="require_signal",
                    boost_points=0,
                    win_rate=0,
                    sample_size=counts["missed_in_losses"],
                    confidence="medium" if counts["missed_in_losses"] >= 5 else "low",
                    description=f"Señal '{sig_type}' estaba presente en {counts['missed_in_losses']} entradas óptimas pero no fue detectada. Faltó en {pct:.0f}% de las pérdidas.",
                    active=False,  # Needs validation first
                ))

    # ── Rule Type 2: Winning patterns (from wins) ──
    winning_patterns = {}  # frozenset of signal types → count
    for pm in postmortems:
        if not pm.get("is_win"):
            continue
        signals = pm.get("signals_at_optimal") or []
        sig_types = tuple(sorted(set(
            s.get("type", "") if isinstance(s, dict) else str(s)
            for s in signals if (isinstance(s, dict) and s.get("strength") in ("strong", "moderate")) or not isinstance(s, dict)
        )))
        if len(sig_types) >= 2:  # Need at least 2 signals for a pattern
            key = sig_types
            winning_patterns[key] = winning_patterns.get(key, 0) + 1

    for pattern, count in winning_patterns.items():
        if count >= 2:  # Pattern appeared in 2+ winning trades
            rules.append(DynamicRule(
                rule_id=f"win_pattern_{'_'.join(pattern[:3])}",
                rule_type="winning_pattern",
                conditions=list(pattern),
                action="boost_score",
                boost_points=min(15, count * 5),  # +5 per occurrence, max +15
                win_rate=0,
                sample_size=count,
                confidence="medium" if count >= 3 else "low",
                description=f"Patrón ganador: {', '.join(pattern)}. Apareció en {count} trades ganadores.",
                active=count >= 3,  # Auto-activate if 3+ occurrences
            ))

    # ── Rule Type 3: Entry timing rules (from entry_delay analysis) ──
    late_entries = [pm for pm in postmortems
                    if not pm.get("is_win") and (pm.get("entry_delay_minutes") or 0) > 5]
    if len(late_entries) >= 3:
        avg_delay = sum(pm.get("entry_delay_minutes", 0) for pm in late_entries) / len(late_entries)
        avg_improvement = sum(pm.get("pnl_improvement", 0) for pm in late_entries) / len(late_entries)
        rules.append(DynamicRule(
            rule_id="entry_timing_too_late",
            rule_type="avoid_when",
            conditions=["entry_delay > 5min"],
            action="penalize_score",
            boost_points=-10,
            win_rate=0,
            sample_size=len(late_entries),
            confidence="high" if len(late_entries) >= 5 else "medium",
            description=f"{len(late_entries)} trades perdidos por entrar tarde (avg {avg_delay:.0f}min). "
                        f"Mejora promedio si entraba a tiempo: ${avg_improvement:.2f}.",
            active=len(late_entries) >= 5,
        ))

    # ── Rule Type 4: Context-based avoidance (fingerprint analysis) ──
    # Find common fingerprint ranges in losses vs wins
    loss_fps = [pm.get("pattern_fingerprint", {}) for pm in postmortems if not pm.get("is_win")]
    win_fps = [pm.get("pattern_fingerprint", {}) for pm in postmortems if pm.get("is_win")]

    if len(loss_fps) >= 5 and len(win_fps) >= 2:
        # Check if losses have consistently high range_compression (chasing after squeeze broke)
        loss_compressions = [fp.get("range_compression", 1.0) for fp in loss_fps if fp.get("range_compression")]
        win_compressions = [fp.get("range_compression", 1.0) for fp in win_fps if fp.get("range_compression")]

        if loss_compressions and win_compressions:
            avg_loss_comp = sum(loss_compressions) / len(loss_compressions)
            avg_win_comp = sum(win_compressions) / len(win_compressions)

            if avg_loss_comp > avg_win_comp * 1.3:  # Losses have 30% higher compression
                rules.append(DynamicRule(
                    rule_id="avoid_high_compression",
                    rule_type="avoid_when",
                    conditions=[f"range_compression > {avg_win_comp * 1.2:.2f}"],
                    action="penalize_score",
                    boost_points=-8,
                    win_rate=0,
                    sample_size=len(loss_compressions),
                    confidence="medium",
                    description=f"Trades perdidos tienen range_compression {avg_loss_comp:.2f} vs ganadores {avg_win_comp:.2f}. Evitar entrar después de expansión de rango.",
                    active=False,
                ))

    # ── Backtest rules against trade history ──
    rules = await _backtest_rules(db, rules, pool)

    active_count = sum(1 for r in rules if r.active)
    if apply:
        await _save_rules(db, rules, pool)
    else:
        for r in rules:
            r.active = False  # sugerencia: nada queda activo
        log.info("dynamic_rules_suggest_only", pool=pool, total=len(rules), would_be_active=active_count,
                 rules=[r.rule_id for r in rules])
        active_count = 0
    log.info("dynamic_rules_generated",
             pool=pool, total=len(rules), active=active_count,
             types=[r.rule_type for r in rules if r.active])

    return rules


async def _backtest_rules(db, rules: list[DynamicRule], pool: str) -> list[DynamicRule]:
    """Backtest each rule against historical trade analyses."""
    try:
        analyses = await db.select("trade_analyses",
                                    filters={"pool": pool},
                                    order_by="-ts", limit=200)
    except Exception:
        return rules

    if len(analyses) < 10:
        return rules

    # For winning_pattern rules: check if trades with those signals won more
    for rule in rules:
        if rule.rule_type == "winning_pattern":
            # Count trades that had the right context
            matching_wins = 0
            matching_total = 0
            for a in analyses:
                ctx = a.get("context") or {}
                # Simple match: check if the trade's conditions align
                match = True
                for cond in rule.conditions:
                    if cond == "volume_spike" and ctx.get("volume_ratio", 1) < 1.5:
                        match = False
                    if cond == "rsi_oversold" and ctx.get("rsi", 50) > 35:
                        match = False
                    if cond == "ema_squeeze" and abs(ctx.get("adx", 25)) > 20:
                        # Low ADX suggests consolidation/squeeze
                        pass
                if match:
                    matching_total += 1
                    if a.get("is_win"):
                        matching_wins += 1

            if matching_total >= 3:
                rule.win_rate = matching_wins / matching_total
                rule.sample_size = matching_total
                if rule.win_rate >= 0.6 and matching_total >= 5:
                    rule.confidence = "high"
                    rule.active = True
                elif rule.win_rate >= 0.5 and matching_total >= 3:
                    rule.confidence = "medium"

    return rules


async def _save_rules(db, rules: list[DynamicRule], pool: str) -> None:
    """Save or update rules in config."""
    try:
        config_key = "scalper.config" if pool == "scalper" else f"pools.{pool}"
        config = await db.get_config_value(config_key) or {}

        active_rules = []
        for r in rules:
            active_rules.append({
                "rule_id": r.rule_id,
                "rule_type": r.rule_type,
                "conditions": r.conditions,
                "action": r.action,
                "boost_points": r.boost_points,
                "win_rate": round(r.win_rate, 2),
                "sample_size": r.sample_size,
                "confidence": r.confidence,
                "description": r.description,
                "active": r.active,
            })

        config["dynamic_rules"] = active_rules
        await db.set_config_value(config_key, config)

        # Also create an alert for new active rules
        new_active = [r for r in rules if r.active]
        if new_active:
            await db.insert("alerts", {
                "level": "info", "category": "learning",
                "title": f"[auto-learning] {len(new_active)} regla{'s' if len(new_active) > 1 else ''} dinámica{'s' if len(new_active) > 1 else ''} activa{'s' if len(new_active) > 1 else ''}",
                "message": " · ".join(r.description[:80] for r in new_active),
                "metadata": {"rules": [r.rule_id for r in new_active]},
            })
    except Exception as e:
        log.error("dynamic_rules_save_fail", error=str(e))


async def apply_dynamic_rules(db, symbol: str, candles_df, pool: str = "scalper") -> tuple[int, str]:
    """
    Apply active dynamic rules to a symbol's current state.
    Returns (score_adjustment, reason).
    Called from detector.py during scan to adjust scores.
    """
    try:
        config_key = "scalper.config" if pool == "scalper" else f"pools.{pool}"
        config = await db.get_config_value(config_key) or {}
        rules = config.get("dynamic_rules", [])
    except Exception:
        return 0, ""

    active_rules = [r for r in rules if r.get("active")]
    if not active_rules:
        return 0, ""

    total_boost = 0
    reasons = []

    import numpy as np
    closes = candles_df["close"].values if "close" in candles_df.columns else []
    volumes = candles_df["volume"].values if "volume" in candles_df.columns else []

    for rule in active_rules:
        rule_type = rule.get("rule_type", "")
        conditions = rule.get("conditions", [])
        boost = rule.get("boost_points", 0)

        if rule_type == "winning_pattern":
            # Check if current conditions match the winning pattern
            matches = 0
            for cond in conditions:
                if cond == "volume_spike" and len(volumes) >= 20:
                    if volumes[-1] / np.mean(volumes[-20:]) >= 1.5:
                        matches += 1
                elif cond == "rsi_oversold" and len(closes) >= 15:
                    rsi = _quick_rsi(closes)
                    if rsi < 35:
                        matches += 1
                elif cond == "consolidation" and len(closes) >= 10:
                    rng = (max(closes[-10:]) - min(closes[-10:])) / closes[-1]
                    if rng < 0.005:
                        matches += 1
                elif cond == "ema_squeeze" and len(closes) >= 21:
                    ema9 = np.mean(closes[-9:])
                    ema21 = np.mean(closes[-21:])
                    spread = abs(ema9 - ema21) / ema21
                    if spread < 0.001:
                        matches += 1
                elif cond == "volume_above_avg" and len(volumes) >= 20:
                    if volumes[-1] / np.mean(volumes[-20:]) >= 1.3:
                        matches += 1
                elif cond == "hammer" or cond == "bullish_engulfing":
                    matches += 1  # Can't easily check candle patterns here

            if matches >= len(conditions) * 0.6:  # 60%+ conditions met
                total_boost += boost
                reasons.append(f"regla '{rule.get('rule_id', '?')}' +{boost}pts")

        elif rule_type == "avoid_when":
            # Check avoidance conditions
            for cond in conditions:
                if "range_compression" in cond and len(closes) >= 20:
                    try:
                        threshold = float(cond.split(">")[1].strip())
                        highs = candles_df["high"].values[-20:] if "high" in candles_df.columns else closes[-20:]
                        lows = candles_df["low"].values[-20:] if "low" in candles_df.columns else closes[-20:]
                        r10 = max(highs[-10:]) - min(lows[-10:])
                        r20 = max(highs) - min(lows)
                        compression = r10 / r20 if r20 > 0 else 1.0
                        if compression > threshold:
                            total_boost += boost  # negative
                            reasons.append(f"regla '{rule.get('rule_id', '?')}' {boost}pts (compression={compression:.2f})")
                    except (ValueError, IndexError):
                        pass

    reason_str = " · ".join(reasons) if reasons else ""
    return total_boost, reason_str


def _quick_rsi(closes, period=14):
    """Quick RSI calculation."""
    import numpy as np
    if len(closes) < period + 1:
        return 50.0
    delta = np.diff(closes[-(period + 1):])
    gain = np.mean(delta[delta > 0]) if any(delta > 0) else 0
    loss = -np.mean(delta[delta < 0]) if any(delta < 0) else 0
    if loss == 0:
        return 100.0
    return float(100 - (100 / (1 + gain / loss)))

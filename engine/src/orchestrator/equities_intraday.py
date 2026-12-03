"""
Pipeline intradía de acciones: velas de 5m de Alpaca → estrategias de apertura → decisión.

Corre cada 5 minutos solo con el mercado abierto (reloj de Alpaca, cubre feriados y medio días).
Ingesta, evalúa y ejecuta en el mismo ciclo: una señal de apertura detectada con dos horas de
retraso no vale nada, así que no depende del ciclo horario de `ingest_market_data` /
`evaluate_strategies`.

Config en `strategies.equities_intraday`:
  enabled      : bool
  shadow       : bool  — si True registra señal, decisión (status "shadow") y alerta, pero no opera
  pool         : "equities"
  timeframe    : "5m"
  universe     : símbolos (si falta, usa el universo del pool)
  strategies   : { alias: { strategy_class, params, min_confidence, enabled } }

Una señal BUY por estrategia, símbolo y día: la primera que aparece queda registrada y las
repeticiones del mismo setup no generan decisiones nuevas.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import structlog

log = structlog.get_logger()

DEFAULT_UNIVERSE = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "TSLA", "META", "AMZN"]
DEFAULT_STRATEGIES = {
    "orb_ny_open": {
        "enabled": True,
        "strategy_class": "orb_intraday",
        "min_confidence": 70,
        "params": {
            "session_tz": "America/New_York",
            "range_start": "09:30",
            "range_minutes": 30,
            "max_entry": "12:00",
            "min_range_candles": 5,
            "min_volume_ratio": 1.3,
            "target_multiplier": 2.5,
            "stop_buffer_atr": 0.3,
        },
    },
    "silver_bullet_5m": {
        "enabled": True,
        "strategy_class": "silver_bullet",
        "min_confidence": 70,
        "params": {"min_rr": 2, "windows": "all", "sweep_lookback": 20,
                   "htf_bias_period": 50, "stop_buffer_pct": 0.001, "displacement_candles": 2},
    },
}
# Pre-apertura / post-cierre en UTC donde ni vale la pena consultar el reloj (NY 09:00–16:30 cubre DST y estándar).
UTC_HOURS_ACTIVE = range(13, 22)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _already_signaled_today(db, strategy_name: str, symbol: str, now: datetime) -> bool:
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    rows = await db.select("strategy_signals", filters={"strategy_name": strategy_name, "symbol": symbol, "action": "BUY"},
                           order_by="-ts", limit=3)
    return any(str(r.get("ts", "")) >= day_start for r in rows)


async def run(now: datetime | None = None) -> None:
    from src.core.db import get_db
    from src.core.config import DBConfig
    from src.data.market_alpaca import AlpacaMarketData
    from src.strategies.registry import get_strategy

    now = now or _utc_now()
    if now.weekday() >= 5 or now.hour not in UTC_HOURS_ACTIVE:
        return

    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()
    c = cfg.get("strategies.equities_intraday", {}) or {}
    if not c.get("enabled", False):
        return

    pool = c.get("pool", "equities")
    timeframe = c.get("timeframe", "5m")
    shadow = bool(c.get("shadow", True))
    universe = c.get("universe") or cfg.pool(pool).get("universe") or DEFAULT_UNIVERSE
    strategies_cfg = c.get("strategies") or DEFAULT_STRATEGIES

    try:
        md = AlpacaMarketData()
    except RuntimeError as e:
        log.error("equities_intraday_no_keys", error=str(e))
        return
    try:
        if not await md.market_open():
            return
        ingested = await md.ingest(universe, timeframe=timeframe, lookback_days=3)
        log.info("equities_intraday_tick", ingested=ingested, symbols=len(universe), shadow=shadow)
        from src.orchestrator.jobs import runtime_set
        runtime_set("ingest", "alpaca", {"at": now.isoformat(), "rows": ingested, "symbols": len(universe)})

        for alias, scfg in strategies_cfg.items():
            if not scfg.get("enabled", True):
                continue
            strategy = get_strategy(scfg.get("strategy_class", alias), scfg.get("params", {}))
            if strategy is None:
                log.warning("equities_intraday_unknown_strategy", alias=alias)
                continue
            strategy.name = alias
            min_conf = float(scfg.get("min_confidence", 70))

            for symbol in universe:
                try:
                    await _evaluate_symbol(db, cfg, md, strategy, alias, symbol, pool, timeframe, min_conf, shadow, now)
                except Exception as e:
                    log.error("equities_intraday_eval_failed", strategy=alias, symbol=symbol, error=str(e), exc_info=True)
    finally:
        await md.close()


async def _evaluate_symbol(db, cfg, md, strategy, alias: str, symbol: str, pool: str, timeframe: str,
                           min_conf: float, shadow: bool, now: datetime) -> None:
    rows = await db.select("ohlcv", filters={"symbol": symbol, "timeframe": timeframe}, order_by="-ts", limit=400)
    if len(rows) < 50:
        return
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col])
    df = df.sort_values("ts").reset_index(drop=True)
    # Solo velas cerradas y recientes: si la última vela es vieja (feed caído), no evaluamos.
    if now - df["ts"].iloc[-1].to_pydatetime() > timedelta(minutes=20):
        log.warning("equities_intraday_stale_data", symbol=symbol, last_ts=str(df["ts"].iloc[-1]))
        return

    signal = strategy.evaluate(df, symbol)
    if signal.action != "BUY":
        return  # las NONE no se persisten acá: serían 8 símbolos × 2 estrategias × 78 ciclos por día
    if await _already_signaled_today(db, alias, symbol, now):
        return

    await db.insert("strategy_signals", {
        "strategy_name": alias, "symbol": symbol, "pool": pool,
        "ts": signal.ts or now.isoformat(), "action": "BUY", "confidence": signal.confidence,
        "entry_price": signal.entry_price, "stop_price": signal.stop_price, "target_price": signal.target_price,
        "reasoning": signal.reasoning, "metadata": {**(signal.metadata or {}), "timeframe": timeframe, "shadow": shadow},
    })
    log.info("equities_intraday_signal", strategy=alias, symbol=symbol, conf=signal.confidence,
             entry=signal.entry_price, stop=signal.stop_price, target=signal.target_price, shadow=shadow)
    if signal.confidence < min_conf:
        return

    from src.portfolio.manager import PortfolioManager
    from src.risk.sizing import compute_position_size
    portfolio = PortfolioManager()
    if await portfolio.has_open_position(symbol, pool):
        return
    pool_cfg = cfg.pool(pool)
    risk_limits = pool_cfg.get("risk_limits", {})
    stops_cfg = pool_cfg.get("stops", {})
    equity = await portfolio.current_equity_pool(pool)
    sizing = compute_position_size(
        equity_usd=equity, entry_price=signal.entry_price, stop_price=signal.stop_price,
        target_price=signal.target_price, is_btc_or_eth=False,
        current_position_pct=await portfolio.current_position_pct_pool(symbol, pool),
        max_risk_per_trade_pct=risk_limits.get("max_risk_per_trade_pct", 0.015),
        max_position_pct=risk_limits.get("max_position_pct", 0.25),
        max_position_btc_eth_pct=risk_limits.get("max_position_btc_eth_pct", 0.3),
        min_position_size_usd=risk_limits.get("min_position_size_usd", 10),
        min_profit_to_commission_ratio=stops_cfg.get("min_profit_to_commission_ratio", 2.0),
    )
    if not sizing.is_viable:
        log.info("equities_intraday_not_viable", strategy=alias, symbol=symbol, reason=getattr(sizing, "reason", None))
        return
    open_count = len(await db.select("positions", filters={"pool": pool}))
    if open_count >= risk_limits.get("max_open_positions", 3):
        return

    decision = await db.insert("decisions", {
        "symbol": symbol, "action": "BUY", "score": signal.confidence, "pool": pool,
        "justification": f"[{alias}] {signal.reasoning}",
        "risks": ["Estrategia intradía en validación: ejecutar solo con el mercado abierto",
                  "Sale por stop/target o al cierre de la sesión"],
        "stop_price": signal.stop_price, "target_price": signal.target_price,
        "size_units": sizing.size_units, "notional_usd": sizing.notional_usd, "entry_price": signal.entry_price,
        "status": "shadow" if shadow else "pending", "requires_confirmation": False,
    })
    await db.insert("alerts", {
        "level": "info", "category": "strategy",
        "title": f"[{alias}] {'SHADOW ' if shadow else ''}BUY {symbol} @ {signal.entry_price:.2f}",
        "message": f"{signal.reasoning}. Stop {signal.stop_price:.2f} · target {signal.target_price:.2f} · ${sizing.notional_usd:.0f}.",
        "metadata": {"decision_id": decision.get("id"), "shadow": shadow},
    })
    if shadow:
        return
    from src.execution.executor import execute_decision
    await execute_decision(decision, pool)

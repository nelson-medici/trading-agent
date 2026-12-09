"""
Core · acumulación escalonada en piso de ciclo (E26).

Evidencia (knowledge/claude/resultados-e26-20261209.md, preregistro prereg-e26-core-acumulacion-piso-20261209.md;
velas 1w Binance 2017-08 → 2026-12, costo 0,20 %): comprar un tramo semanal de igual nocional mientras el activo
está ≥ 50 % bajo su máximo histórico Y cierra la semana bajo su EMA200 semanal rindió a 52 semanas +86 % por tramo en
BTC (99 % positivos, peor −3 %, n 67) y +60 % en ETH (80 % positivos, peor −42 %, n 147), contra +34 % / +44 % del DCA
semanal sin filtro. PRELIMINAR: ≈3 ciclos, tramos autocorrelados, BTC/ETH son sobrevivientes, sin holdout. La
validación decisoria es prospectiva (estrategia `core_accum`, medida aparte).

Regla
  cuándo   : una vez por vela semanal CERRADA (Binance, semana que abre el lunes 00:00 UTC)
  compra   : un tramo de `tranche_usd` por activo si DD desde el máximo ≥ `dd_entry` y cierre < EMA`ema_weeks` semanal
  tope     : el costo desplegado del pool no supera `max_deploy_pct` del capital del pool
  salida   : todo el activo cuando el cierre semanal ≥ `exit_mult` × costo medio, o el DD vuelve a ≤ `dd_exit`
  stop     : ninguno (E24: los stops se llevan el EV en compras de piso). El riesgo se acota con tamaño y tope.

Modo (src/risk/entry_mode.py): 'shadow' por defecto (decisions.status='shadow', sin capital). Opera con capital
solo con strategies.core_accum.mode = "live" en config. Rollback: mode = "shadow" o enabled = false (en caliente).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import structlog

from src.risk.entry_mode import LIVE, strategy_entry_mode

log = structlog.get_logger()

TAG = "[core_accum]"
STRATEGY = "core_accum"
DEFAULTS = {
    "enabled": True,
    "mode": "shadow",
    "pool": "core",
    "universe": ["BTC/USDT", "ETH/USDT"],
    "tranche_usd": 6.0,
    "max_deploy_pct": 0.80,
    "dd_entry": 0.50,
    "dd_exit": 0.20,
    "exit_mult": 2.0,
    "ema_weeks": 200,
    "min_weeks": 60,
}
# Precios "inalcanzables" para que el vigilante de posiciones no aplique stop/target/TP parcial
# (además, watch_positions saltea las posiciones core_accum). Stop > 0 y < entrada → se lee como LONG.
STOP_SENTINEL_FRAC = 1e-6
TARGET_SENTINEL_MULT = 1e6


def weekly_state(rows: list[dict], now: datetime, ema_weeks: int = 200) -> dict | None:
    """Estado de la última semana CERRADA antes de `now`.

    rows: velas 1w {ts (apertura), high, close}. La semana en formación se descarta (abre + 7 d > now).
    ATH = máximo de los máximos de semanas cerradas hasta esa semana inclusive. EMA sembrada en el primer cierre
    (igual que el backtest E26). Devuelve None si no hay velas cerradas."""
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df = df.drop_duplicates("ts").sort_values("ts")
    df = df[df["ts"] + pd.Timedelta(days=7) <= pd.Timestamp(now)]
    if df.empty:
        return None
    close = pd.to_numeric(df["close"]).astype(float)
    high = pd.to_numeric(df["high"]).astype(float)
    ema = close.ewm(alpha=2 / (ema_weeks + 1), adjust=False).mean()
    ath = float(high.max())
    c = float(close.iloc[-1])
    return {
        "week_open": df["ts"].iloc[-1],
        "week_close_at": df["ts"].iloc[-1] + pd.Timedelta(days=7),
        "close": c,
        "ath": ath,
        "dd": c / ath - 1.0,
        "ema": float(ema.iloc[-1]),
        "weeks": int(len(df)),
    }


def entry_signal(st: dict, dd_entry: float = 0.50) -> bool:
    return st["dd"] <= -abs(dd_entry) and st["close"] < st["ema"]


def exit_signal(st: dict, avg_cost: float, exit_mult: float = 2.0, dd_exit: float = 0.20) -> str | None:
    if avg_cost > 0 and st["close"] >= exit_mult * avg_cost:
        return "accum_target"
    if st["dd"] >= -abs(dd_exit):
        return "accum_recovered"
    return None


def _tagged(rows: list[dict], since: pd.Timestamp, action: str, statuses: tuple[str, ...]) -> list[dict]:
    out = []
    for d in rows:
        if not (d.get("justification") or "").startswith(TAG):
            continue
        if d.get("action") != action or d.get("status") not in statuses:
            continue
        if pd.to_datetime(d["created_at"], utc=True) >= since:
            out.append(d)
    return out


def shadow_book(decisions: list[dict]) -> tuple[float, float]:
    """(unidades, costo) de los tramos en sombra abiertos: BUY shadow posteriores al último SELL shadow."""
    tagged = sorted((d for d in decisions if (d.get("justification") or "").startswith(TAG) and d.get("status") == "shadow"),
                    key=lambda d: pd.to_datetime(d["created_at"], utc=True))
    units = cost = 0.0
    for d in tagged:
        if d.get("action") == "SELL":
            units = cost = 0.0
        elif d.get("action") == "BUY":
            units += float(d.get("size_units") or 0)
            cost += float(d.get("notional_usd") or 0)
    return units, cost


async def run(db, md, cfg: dict, now: datetime | None = None, equity: float | None = None,
              execute_new=None, execute_add=None, close_position=None) -> list[dict]:
    c = {**DEFAULTS, **(cfg or {})}
    if not c["enabled"]:
        return []
    now = now or datetime.now(timezone.utc)
    mode = strategy_entry_mode(c)
    pool = c["pool"]
    created: list[dict] = []

    positions = await db.select("positions", filters={"pool": pool})
    if equity is None:
        from src.portfolio.manager import PortfolioManager
        equity = await PortfolioManager().current_equity_pool(pool)
    deployed = sum(float(p["size_units"]) * float(p["entry_price"]) for p in positions)

    for symbol in c["universe"]:
        try:
            rows = await md.fetch_ohlcv(symbol, "1w", 1000)
            st = weekly_state(rows, now, int(c["ema_weeks"]))
            if st is None or st["weeks"] < int(c["min_weeks"]):
                log.info("core_accum_skip_history", symbol=symbol, weeks=(st or {}).get("weeks"))
                continue
            recent = await db.select("decisions", filters={"symbol": symbol, "pool": pool}, order_by="-created_at", limit=200)
            done_statuses = ("pending", "executed", "shadow")
            if _tagged(recent, st["week_close_at"], "BUY", done_statuses) or _tagged(recent, st["week_close_at"], "SELL", done_statuses):
                continue   # esta semana ya se procesó

            pos = next((p for p in positions if p["symbol"] == symbol), None)
            own = pos if pos is not None and pos.get("strategy") == STRATEGY else None
            ticker = await md.fetch_ticker(symbol)
            price = float(ticker.get("last") or 0)
            if price <= 0:
                continue

            # 1) salida
            if mode == LIVE and own is not None:
                reason = exit_signal(st, float(own["entry_price"]), float(c["exit_mult"]), float(c["dd_exit"]))
                if reason:
                    d = await db.insert("decisions", {
                        "symbol": symbol, "action": "SELL", "score": 0, "pool": pool, "status": "executed",
                        "justification": f"{TAG} Salida ({reason}): cierre semanal {st['close']:,.2f}, costo medio "
                                         f"{float(own['entry_price']):,.2f}, DD {st['dd']*100:.0f} %.",
                        "risks": [], "stop_price": 0, "target_price": 0, "size_units": float(own["size_units"]),
                        "notional_usd": float(own["size_units"]) * price, "entry_price": price,
                        "requires_confirmation": False,
                    })
                    if close_position is None:
                        from src.orchestrator.jobs import _close_paper_position as close_position
                    await close_position(own, price, reason)
                    created.append(d)
                    deployed -= float(own["size_units"]) * float(own["entry_price"])
                    continue
            elif mode != LIVE:
                units, cost = shadow_book(recent)
                if units > 0:
                    reason = exit_signal(st, cost / units, float(c["exit_mult"]), float(c["dd_exit"]))
                    if reason:
                        d = await db.insert("decisions", {
                            "symbol": symbol, "action": "SELL", "score": 0, "pool": pool, "status": "shadow",
                            "justification": f"{TAG} SOMBRA salida ({reason}): cierre semanal {st['close']:,.2f}, "
                                             f"costo medio {cost / units:,.2f}, resultado {(units * price / cost - 1) * 100:+.1f} %.",
                            "risks": [], "stop_price": 0, "target_price": 0, "size_units": units,
                            "notional_usd": units * price, "entry_price": price, "requires_confirmation": False,
                        })
                        created.append(d)
                        continue

            # 2) entrada
            if not entry_signal(st, float(c["dd_entry"])):
                log.info("core_accum_no_entry", symbol=symbol, dd=round(st["dd"], 3), below_ema=st["close"] < st["ema"])
                continue
            if pos is not None and own is None:
                log.info("core_accum_skip_foreign_position", symbol=symbol)
                continue
            notional = float(c["tranche_usd"])
            cap = float(c["max_deploy_pct"]) * float(equity)
            if mode == LIVE and deployed + notional > cap:
                log.info("core_accum_cap_reached", symbol=symbol, deployed=round(deployed, 2), cap=round(cap, 2))
                continue
            justification = (
                f"{TAG} Tramo semanal en piso de ciclo: DD {st['dd']*100:.0f} % del máximo {st['ath']:,.2f}, cierre semanal "
                f"{st['close']:,.2f} bajo EMA{int(c['ema_weeks'])} semanal {st['ema']:,.2f}. Sin stop; sale al duplicar el costo "
                f"medio o con DD ≤ {float(c['dd_exit'])*100:.0f} %. E26 (preliminar): a 52 sem +86 % BTC / +60 % ETH por tramo."
            )
            decision = {
                "symbol": symbol, "action": "BUY", "score": round(min(99.0, abs(st["dd"]) * 100), 1), "pool": pool,
                "justification": justification,
                "risks": ["Sin stop: puede caer otro 30–50 % antes del piso (peor tramo histórico a 26 sem: −61 % en ETH)",
                          "Evidencia preliminar: ≈3 ciclos, sin holdout; horizonte 6–24 meses"],
                "stop_price": price * STOP_SENTINEL_FRAC, "target_price": price * TARGET_SENTINEL_MULT,
                "size_units": notional / price, "notional_usd": notional, "entry_price": price,
                "requires_confirmation": False,
            }
            if mode != LIVE:
                d = await db.insert("decisions", {**decision, "status": "shadow",
                                                  "risks": decision["risks"] + ["SOMBRA: core_accum en validación; sin capital"]})
                created.append(d)
                continue
            d = await db.insert("decisions", {**decision, "status": "pending"})
            if own is None:
                if execute_new is None:
                    from src.execution.executor import execute_decision as execute_new
                order = await execute_new(d, pool)
                if order is not None:
                    await db.update("positions", {"strategy": STRATEGY}, {"symbol": symbol, "pool": pool})
            else:
                if execute_add is None:
                    from src.execution.executor import execute_add
                order = await execute_add(d, own, pool)
            if order is None:
                continue
            deployed += notional
            created.append(d)
            await db.insert("alerts", {
                "level": "info", "category": "position",
                "title": f"[acumulación] Tramo {symbol} ${notional:.0f} a ${price:,.2f}",
                "message": f"DD {st['dd']*100:.0f} % del máximo, bajo EMA200 semanal. Desplegado en Core: ${deployed:.0f} de ${cap:.0f}.",
                "metadata": {"symbol": symbol, "pool": pool, "strategy": STRATEGY},
            })
            log.info("core_accum_tranche", symbol=symbol, price=price, notional=notional, deployed=round(deployed, 2))
        except Exception as e:
            log.error("core_accum_failed", symbol=symbol, error=str(e), exc_info=True)
    return created

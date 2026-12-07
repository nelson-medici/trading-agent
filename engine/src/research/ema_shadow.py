"""Shadow prospectivo: cruce EMA20/50 diario como señal de tendencia (long-only, spot, sin apalancamiento).

Preregistro: claude/ema-trend-shadow-prereg-20261203.md. Parámetros fijos (20/50): cambiarlos = otra variante,
con su propio preregistro. No opera ni toca capital: solo registra en `strategy_signals` (pool "research",
metadata.shadow=true). La evaluación se recalcula de forma determinística con scripts/ema_shadow_report.py.

Lo llama el job `daily_history` (00:50 UTC) justo después de bajar el diario, así que siempre usa barras completas.
  - cruce al alza  → action BUY  (entrada simulada en la apertura siguiente)
  - cruce a la baja → action SELL (salida simulada en la apertura siguiente)
Idempotente por (símbolo, fecha de barra). Las señales registradas con más de 6 h de atraso sobre el cierre de la barra
se marcan late=true y NO cuentan como prospectivas. En la primera corrida solo se registra la última barra.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import structlog

from src.research.daily_history import DATA_DIR, ENGINE, UNIVERSE

log = structlog.get_logger()

STRATEGY = "ema_trend_1d"
FAST, SLOW = 20, 50
CATCHUP_BARS = 5
LATE_AFTER = timedelta(hours=6)
MIN_BARS = 250
START_FILE = ENGINE / "data" / "ema_shadow_start.json"


def db_symbol(sym: str) -> str:
    """Yahoo 'BTC-USD' → símbolo del sistema 'BTC/USDT'; acciones y ETFs no cambian."""
    return sym.replace("-USD", "/USDT") if sym.endswith("-USD") else sym


def ema_state(close: pd.Series) -> pd.DataFrame:
    e20 = close.ewm(span=FAST, adjust=False).mean()
    e50 = close.ewm(span=SLOW, adjust=False).mean()
    bull = e20 > e50
    prev = bull.shift(1, fill_value=bool(bull.iloc[0])) if len(bull) else bull  # 1ª barra: sin cruce
    return pd.DataFrame({"close": close, "ema20": e20, "ema50": e50, "bull": bull,
                         "cross_up": bull & ~prev, "cross_dn": ~bull & prev})


def pending_signals(state: pd.DataFrame, now: datetime, bars: int) -> list[dict]:
    """Cruces dentro de las últimas `bars` barras completas, más antiguo primero."""
    out = []
    for ts, r in state.tail(bars).iterrows():
        if not (r["cross_up"] or r["cross_dn"]):
            continue
        bar_close = datetime(ts.year, ts.month, ts.day, tzinfo=timezone.utc) + timedelta(days=1)
        out.append({"bar_date": ts.date().isoformat(), "action": "BUY" if r["cross_up"] else "SELL",
                    "close": float(r["close"]), "ema20": float(r["ema20"]), "ema50": float(r["ema50"]),
                    "late": (now - bar_close) > LATE_AFTER})
    return out


def _load_start(states: dict[str, bool], now: datetime) -> tuple[dict, bool]:
    if START_FILE.exists():
        return json.loads(START_FILE.read_text(encoding="utf-8")), False
    data = {"start": now.date().isoformat(), "bull_at_start": states,
            "note": "Desde esta fecha corre el shadow. Los activos en tendencia alcista al inicio empiezan fuera "
                    "hasta su próximo cruce al alza (misma regla que el backtest)."}
    START_FILE.parent.mkdir(parents=True, exist_ok=True)
    START_FILE.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data, True


async def record_signals(now: datetime | None = None) -> int:
    from src.core.db import get_db
    now = now or datetime.now(timezone.utc)
    states: dict[str, pd.DataFrame] = {}
    for sym in UNIVERSE:
        p = DATA_DIR / f"{sym}_1d.pkl"
        if not p.exists():
            continue
        df = pd.read_pickle(p)
        if len(df) >= MIN_BARS:
            states[sym] = ema_state(df["Close"])
    if not states:
        return 0
    _, first_run = _load_start({s: bool(st["bull"].iloc[-1]) for s, st in states.items()}, now)
    bars = 1 if first_run else CATCHUP_BARS
    db = get_db()
    created = 0
    for sym, st in states.items():
        sigs = pending_signals(st, now, bars)
        if not sigs:
            continue
        dsym = db_symbol(sym)
        existing = await db.select("strategy_signals", filters={"strategy_name": STRATEGY, "symbol": dsym},
                                   order_by="-ts", limit=30)
        seen = {(r.get("metadata") or {}).get("bar_date") for r in existing}
        for s in sigs:
            if s["bar_date"] in seen:
                continue
            await db.insert("strategy_signals", {
                "strategy_name": STRATEGY, "symbol": dsym, "pool": "research", "ts": now.isoformat(),
                "action": s["action"], "confidence": None, "entry_price": s["close"],
                "stop_price": None, "target_price": None,
                "reasoning": (f"Cruce EMA{FAST}/{SLOW} diario {'al alza' if s['action'] == 'BUY' else 'a la baja'} en la barra "
                              f"{s['bar_date']} (cierre {s['close']:.6g}). Ejecución simulada: apertura siguiente. Shadow."),
                "metadata": {"shadow": True, "timeframe": "1d", "bar_date": s["bar_date"], "ema20": s["ema20"],
                             "ema50": s["ema50"], "rule": f"ema{FAST}_{SLOW}_cross", "exec": "next_open",
                             "late": s["late"], "long_only": True, "spot": True},
            })
            created += 1
            log.info("ema_shadow_signal", symbol=dsym, action=s["action"], bar=s["bar_date"], late=s["late"])
    return created

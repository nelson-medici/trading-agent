"""
Resolución de las decisiones en sombra (status='shadow').

Cada decisión en sombra se resuelve contra las velas 1h posteriores a su creación, igual que se habría
gestionado en vivo: stop y target fijos de la decisión, salida por tiempo a `horizon_h` horas.
Conservador: si stop y target caen en la misma vela, cuenta el stop. Costo `cost_side` por lado.
Solo se resuelven decisiones cuyo horizonte ya terminó (sin mirar el futuro de las pendientes).

El job diario publica el resumen por fuente (score por pool y cada estrategia) en alerts category='research',
para que la revisión diaria/semanal compare sombra vs vivo sin acceso a la notebook.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pandas as pd
import structlog

log = structlog.get_logger()

HORIZON_H = 72
COST_SIDE = 0.001
# Sombras de equities_intraday (5m, salida al cierre de la sesión): otra mecánica, no se resuelven acá.
INTRADAY_SOURCES = {"orb_ny_open", "silver_bullet_5m"}


@dataclass
class ShadowOutcome:
    net_pct: float
    exit_reason: str  # stop | target | time
    bars: int


def resolve_decision(decision: dict, candles: pd.DataFrame, horizon_h: int = HORIZON_H,
                     cost_side: float = COST_SIDE) -> ShadowOutcome | None:
    """Resuelve una decisión con velas 1h (columnas ts, high, low, close). None si no hay velas suficientes."""
    created = pd.to_datetime(decision["created_at"], utc=True)
    end = created + pd.Timedelta(hours=horizon_h)
    df = candles.copy()
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    # Solo velas que abren después de la decisión (la vela en curso no se usa: evita mirar dentro de ella).
    df = df[(df["ts"] >= created) & (df["ts"] < end)].sort_values("ts")
    if df.empty:
        return None
    entry = float(decision["entry_price"])
    stop = float(decision["stop_price"])
    target = float(decision["target_price"])
    short = str(decision.get("action", "BUY")).upper() == "SELL"
    exit_price, reason, bars = None, "time", len(df)
    for i, (h, l) in enumerate(zip(df["high"].astype(float), df["low"].astype(float)), start=1):
        hit_stop = h >= stop if short else l <= stop
        hit_target = l <= target if short else h >= target
        if hit_stop:
            exit_price, reason, bars = stop, "stop", i
            break
        if hit_target:
            exit_price, reason, bars = target, "target", i
            break
    if exit_price is None:
        exit_price = float(df["close"].iloc[-1])
    gross = (entry - exit_price) / entry if short else (exit_price - entry) / entry
    return ShadowOutcome(net_pct=gross - 2 * cost_side, exit_reason=reason, bars=bars)


def source_of(decision: dict) -> str:
    """Fuente legible: 'score:<pool>' o el tag de la estrategia ('[donchian_breakout]' → 'donchian_breakout')."""
    j = (decision.get("justification") or "").strip()
    tag = j[1:j.index("]")] if j.startswith("[") and "]" in j else "?"
    pool = decision.get("pool") or "?"
    return f"score:{pool}" if tag == pool else tag


def summarize(outcomes: list[tuple[str, ShadowOutcome]]) -> dict:
    out: dict[str, dict] = {}
    for src, o in outcomes:
        d = out.setdefault(src, {"n": 0, "wins": 0, "sum": 0.0, "gain": 0.0, "loss": 0.0})
        d["n"] += 1
        d["wins"] += int(o.net_pct > 0)
        d["sum"] += o.net_pct
        if o.net_pct > 0:
            d["gain"] += o.net_pct
        else:
            d["loss"] += -o.net_pct
    for d in out.values():
        d["ev_pct"] = round(100 * d["sum"] / d["n"], 3)
        d["pf"] = round(d["gain"] / d["loss"], 2) if d["loss"] > 0 else None
        d["hit"] = round(d["wins"] / d["n"], 3)
        for k in ("sum", "gain", "loss"):
            d.pop(k)
    return out


async def run_shadow_decisions_report(db=None, horizon_h: int = HORIZON_H) -> dict:
    """Resuelve las sombras con horizonte cumplido y publica el resumen en alerts (category='research')."""
    if db is None:
        from src.core.db import get_db
        db = get_db()
    rows = await db.select("decisions", filters={"status": "shadow"}, order_by="-created_at", limit=2000)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=horizon_h)
    outcomes: list[tuple[str, ShadowOutcome]] = []
    pending = 0
    cache: dict[str, pd.DataFrame] = {}
    for d in rows or []:
        if pd.to_datetime(d["created_at"], utc=True) > cutoff:
            pending += 1
            continue
        if not d.get("stop_price") or not d.get("target_price") or not d.get("entry_price"):
            continue
        sym = d["symbol"]
        if sym not in cache:
            c = await db.select("ohlcv", ["ts", "high", "low", "close"],
                                filters={"symbol": sym, "timeframe": "1h"}, order_by="-ts", limit=2000)
            cache[sym] = pd.DataFrame(c or [], columns=["ts", "high", "low", "close"])
        if cache[sym].empty:
            continue
        src = source_of(d)
        if src in INTRADAY_SOURCES:  # salen al cierre de la sesión, no a 72 h: se miden aparte
            continue
        try:
            o = resolve_decision(d, cache[sym], horizon_h)
        except Exception as e:
            log.warning("shadow_decision_unresolvable", id=d.get("id"), error=str(e))
            continue
        if o is not None:
            outcomes.append((src, o))
    summary = summarize(outcomes)
    lines = [f"{k}: n {v['n']}, acierto {v['hit']:.0%}, EV neto {v['ev_pct']:+.2f} %, PF {v['pf']}"
             for k, v in sorted(summary.items())]
    await db.insert("alerts", {
        "level": "info", "category": "research",
        "title": f"[sombra] entradas sin validar: {len(outcomes)} resueltas, {pending} en curso",
        "message": "; ".join(lines) if lines else "Sin decisiones en sombra resueltas todavía.",
        "metadata": {"summary": summary, "pending": pending, "horizon_h": horizon_h, "cost_side": COST_SIDE},
    })
    log.info("shadow_decisions_report", resolved=len(outcomes), pending=pending)
    return summary

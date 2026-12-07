"""Shadow prospectivo del evento E10: continuación bajista tras caída extrema en régimen bajista (SOLO registra).

Preregistro: claude/postmortem-crash-y-E10-20261206.md. Regla fija (cambiarla = otra variante con su preregistro):
  - Universo: BTC ETH SOL XRP DOGE BNB (pickles diarios de Yahoo, los mismos que usa ema_shadow).
  - Última barra diaria cerrada d: r = retorno diario; z = (r - media60) / std60, con media y std de los 60
    retornos ANTERIORES a d (d excluida; std muestral, ddof=1).
  - Régimen bajista: EMA20 < EMA50 (adjust=False) al cierre de d.
  - Evento: z <= -2.5 y régimen bajista.
  - Señal: short simulado a la apertura de d+1; barrera b = 1.5*std60*sqrt(7); target = entrada*(1-b),
    stop = entrada*(1+b); horizonte 7 días; costo 0.20 %. Aquí target/stop se calculan sobre el cierre de d
    (referencia); la evaluación usa la apertura real de d+1.
No opera ni toca capital: escribe en `strategy_signals` (pool "research", metadata.shadow=true).
Idempotente por (símbolo, fecha de barra). `late` = registrada >6 h después del cierre de la barra.
En la primera corrida solo se evalúa la última barra. Lo llama el job `daily_history` tras bajar el diario.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import structlog

from src.research.daily_history import CRYPTO, DATA_DIR, ENGINE

log = structlog.get_logger()

STRATEGY = "e10_down_continuation"
PREREG = "claude/postmortem-crash-y-E10-20261206.md"
WINDOW = 60
Z_THRESHOLD = -2.5
BARRIER_MULT = 1.5
HORIZON_DAYS = 7
COST_PCT = 0.20
FAST, SLOW = 20, 50
MIN_BARS = WINDOW + SLOW + 1
LATE_AFTER = timedelta(hours=6)
START_FILE = ENGINE / "data" / "e10_shadow_start.json"


def db_symbol(sym: str) -> str:
    return sym.replace("-USD", "/USDT")


def detect_event(df: pd.DataFrame) -> dict | None:
    """Evalúa la ÚLTIMA barra de `df` (columna Close, índice fecha). Pura y causal: nada posterior a d."""
    close = df["Close"].astype(float)
    if len(close) < MIN_BARS:
        return None
    rets = close.pct_change()
    r = float(rets.iloc[-1])
    prev = rets.iloc[-1 - WINDOW:-1]              # 60 retornos anteriores a d
    if len(prev) < WINDOW or prev.isna().any() or not math.isfinite(r):
        return None
    std60 = float(prev.std())                     # ddof=1
    if not std60 > 0:
        return None
    z = (r - float(prev.mean())) / std60
    ema_f = float(close.ewm(span=FAST, adjust=False).mean().iloc[-1])
    ema_s = float(close.ewm(span=SLOW, adjust=False).mean().iloc[-1])
    if not (z <= Z_THRESHOLD and ema_f < ema_s):
        return None
    b = BARRIER_MULT * std60 * math.sqrt(HORIZON_DAYS)
    ref = float(close.iloc[-1])
    ts = close.index[-1]
    return {"bar_date": ts.date().isoformat(), "z": float(z), "std60": std60, "b": b, "ret": r,
            "close": ref, "ema20": ema_f, "ema50": ema_s,
            "target": ref * (1 - b), "stop": ref * (1 + b)}


def is_late(bar_date: str, now: datetime) -> bool:
    d = datetime.fromisoformat(bar_date).replace(tzinfo=timezone.utc)
    return (now - (d + timedelta(days=1))) > LATE_AFTER


def _ensure_start(now: datetime) -> bool:
    """True si es la primera corrida (crea el archivo de inicio)."""
    if START_FILE.exists():
        return False
    START_FILE.parent.mkdir(parents=True, exist_ok=True)
    START_FILE.write_text(json.dumps({"start": now.date().isoformat(), "prereg": PREREG,
                                      "note": "Desde esta fecha corre el shadow E10. Solo registra."}, indent=1),
                          encoding="utf-8")
    return True


async def record_signals(now: datetime | None = None) -> int:
    from src.core.db import get_db
    now = now or datetime.now(timezone.utc)
    frames: dict[str, pd.DataFrame] = {}
    for sym in CRYPTO:
        p = DATA_DIR / f"{sym}_1d.pkl"
        if p.exists():
            try:
                frames[sym] = pd.read_pickle(p)
            except Exception as e:  # un pickle roto no corta el registro de los demás
                log.warning("e10_shadow_read_failed", symbol=sym, error=str(e))
    if not frames:
        return 0
    first_run = _ensure_start(now)
    db = get_db()
    created = 0
    for sym, df in frames.items():
        # Primera corrida: solo la última barra. Luego: últimas 5 (catch-up), siempre causal por barra.
        n_back = 1 if first_run else 5
        events = []
        for k in range(n_back):
            sub = df.iloc[: len(df) - k]
            ev = detect_event(sub)
            if ev:
                events.append(ev)
        if not events:
            continue
        dsym = db_symbol(sym)
        existing = await db.select("strategy_signals", filters={"strategy_name": STRATEGY, "symbol": dsym},
                                   order_by="-ts", limit=30)
        seen = {(r.get("metadata") or {}).get("bar_date") for r in existing}
        for ev in sorted(events, key=lambda e: e["bar_date"]):
            if ev["bar_date"] in seen:
                continue
            late = is_late(ev["bar_date"], now)
            await db.insert("strategy_signals", {
                "strategy_name": STRATEGY, "symbol": dsym, "pool": "research", "ts": now.isoformat(),
                "action": "SELL", "confidence": 0, "entry_price": ev["close"],
                "stop_price": ev["stop"], "target_price": ev["target"],
                "reasoning": (f"Evento E10 en barra {ev['bar_date']}: retorno {ev['ret'] * 100:+.1f}% (z={ev['z']:.2f}) "
                              f"con EMA20<EMA50. Short simulado a la apertura siguiente, barrera ±{ev['b'] * 100:.1f}%, "
                              f"horizonte {HORIZON_DAYS}d. Solo shadow, no opera."),
                "metadata": {"shadow": True, "z": ev["z"], "std60": ev["std60"], "b": ev["b"],
                             "bar_date": ev["bar_date"], "late": late, "prereg": PREREG},
            })
            created += 1
            log.info("e10_shadow_signal", symbol=dsym, bar=ev["bar_date"], z=round(ev["z"], 2), late=late)
    return created

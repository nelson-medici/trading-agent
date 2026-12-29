"""Job diario: registra en `predictions` el pronóstico de horizonte de cada activo configurado.

Config opcional `forecast.horizon`: {"enabled": true, "symbols": {"BTC/USDT": "BTC-USD", "ETH/USDT": "ETH-USD"}}.
Una predicción por símbolo, horizonte y día UTC (idempotente: si ya existe hoy, no duplica).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import numpy as np
import structlog

from src.forecast.horizon import forecast, HORIZONS_DAYS

log = structlog.get_logger()

SOURCE = "horizon_forecast"
DEFAULT_SYMBOLS = {"BTC/USDT": "BTC-USD", "ETH/USDT": "ETH-USD"}


def _daily_closes(yahoo_symbol: str) -> np.ndarray:
    import yfinance as yf
    df = yf.Ticker(yahoo_symbol).history(period="max", interval="1d", auto_adjust=False)
    df = df[df["Close"] > 0]
    return df["Close"].to_numpy(dtype=float)


_lock = asyncio.Lock()  # el job horario y el del arranque no deben leer "falta hoy" a la vez


async def run(now: datetime | None = None) -> int:
    async with _lock:
        return await _run(now)


async def _run(now: datetime | None) -> int:
    from src.core.db import get_db
    from src.core.config import DBConfig
    now = now or datetime.now(timezone.utc)
    db = get_db()
    cfg = DBConfig(db)
    await cfg.refresh()
    c = cfg.get("forecast.horizon", {}) or {}
    if not c.get("enabled", True):
        return 0
    symbols: dict[str, str] = c.get("symbols") or DEFAULT_SYMBOLS
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    created = 0
    for symbol, ysym in symbols.items():
        try:
            existing = await db.select("predictions", filters={"symbol": symbol, "source": SOURCE}, order_by="-predicted_at", limit=len(HORIZONS_DAYS))
            if any(str(p.get("predicted_at", "")) >= day_start for p in existing):
                continue
            closes = await asyncio.to_thread(_daily_closes, ysym)
            fcs = forecast(closes)
            if not fcs:
                log.warning("horizon_forecast_insufficient_history", symbol=symbol, n=len(closes))
                continue
            price = float(closes[-1])
            rows = []
            for f in fcs:
                bias = "bullish" if f.p_up >= 0.5 else "bearish"
                conf = max(f.p_up, 1 - f.p_up)
                rows.append({
                    "symbol": symbol, "pool": "research", "source": SOURCE,
                    "predicted_at": now.isoformat(), "bias": bias, "confidence": round(conf, 4),
                    "price_at_prediction": price,
                    "expected_target": price * f.median_mult, "expected_stop": None,
                    "expected_move_pct": round((f.median_mult - 1) * 100, 3),
                    "eval_window_hours": f.horizon_days * 24, "status": "pending",
                    "context": {"eval_mode": "terminal", "interval80": [round(f.p10_mult, 4), round(f.p90_mult, 4)],
                                "p_up": round(f.p_up, 4), "n": f.n, "episodes": f.episodes,
                                "conditioning": f.conditioning, "regime": f.regime,
                                "method": "empirico_condicional_v1", "calibrated": False},
                    "notes": (f"Horizonte {f.horizon_days}d · régimen {f.regime} · muestra {f.conditioning} "
                              f"(n={f.n}, episodios={f.episodes}) · P(sube)={f.p_up:.0%} · mediana x{f.median_mult:.2f} "
                              f"· 80% [x{f.p10_mult:.2f}, x{f.p90_mult:.2f}]. Acierto = termina del lado previsto."),
                })
            await db.insert("predictions", rows)  # todos los horizontes juntos: nunca queda un día a medias
            created += len(rows)
            log.info("horizon_forecast_registered", symbol=symbol, price=round(price, 2), regime=fcs[0].regime,
                     p_up={f.horizon_days: round(f.p_up, 2) for f in fcs})
        except Exception as e:
            log.error("horizon_forecast_failed", symbol=symbol, error=str(e), exc_info=True)
    return created

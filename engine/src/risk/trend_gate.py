"""
Compuerta de tendencia para entradas long de swing (core / tactical).

Regla: solo se abre un long si el precio del activo está por encima de su media de N velas de 4h
(por defecto 100 ≈ 17 días). Es la única regla direccional que se sostuvo en las dos mitades del
backtest de un año (scripts/backtest_swing.py: +10,7% contra −34,5% de comprar y mantener), y su
aporte es sobre todo no estar comprado durante las caídas.

Si no se puede calcular (sin datos, error de red), la compuerta queda CERRADA: ante la duda no se compra.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import structlog

log = structlog.get_logger()

_TTL_SEC = 900
_cache: dict[tuple[str, int], tuple[float, "TrendState"]] = {}
_md = None


@dataclass
class TrendState:
    ok: bool                 # True = se permite abrir long
    price: float | None
    sma: float | None
    bars: int
    reason: str

    @property
    def dist_pct(self) -> float | None:
        return (self.price / self.sma - 1) * 100 if self.price and self.sma else None


def evaluate(closes: list[float], bars: int = 100) -> TrendState:
    """closes: cierres de velas de 4h YA CERRADAS, de más vieja a más nueva."""
    if len(closes) < bars:
        return TrendState(False, closes[-1] if closes else None, None, bars,
                          f"historia insuficiente ({len(closes)}/{bars} velas de 4h)")
    sma = sum(closes[-bars:]) / bars
    price = closes[-1]
    ok = price > sma
    return TrendState(ok, price, sma, bars,
                      f"precio {'sobre' if ok else 'bajo'} su media de {bars} velas de 4h ({(price / sma - 1) * 100:+.1f}%)")


async def long_allowed(symbol: str, bars: int = 100) -> TrendState:
    key = (symbol, bars)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _TTL_SEC:
        return hit[1]
    try:
        global _md
        if _md is None:
            from src.data.market_crypto import CryptoMarketData
            _md = CryptoMarketData()
        rows = await _md.fetch_ohlcv(symbol, "4h", bars + 5)
        closes = [float(r["close"]) for r in rows][:-1]     # la última vela está en formación
        state = evaluate(closes, bars)
    except Exception as e:
        log.warning("trend_gate_failed", symbol=symbol, error=str(e))
        return TrendState(False, None, None, bars, f"no se pudo calcular la tendencia ({str(e)[:60]}): no se compra")
    _cache[key] = (time.time(), state)
    return state

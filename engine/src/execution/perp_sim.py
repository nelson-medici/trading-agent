"""
Simulación PURA de futuros perpetuos USDⓈ-M de Binance (SIMULADO: sin red, sin claves, sin órdenes).

Costos de referencia (VIP0, sin descuento BNB): taker 0,05 %/lado, maker 0,02 %/lado. Slippage por
defecto 0,02 %/lado (parámetro). Apalancamiento máximo permitido por el proyecto: 3x.

Convenciones:
  side: "LONG" | "SHORT" (insensible a mayúsculas).
  funding_payment devuelve un COSTO con signo: positivo = el trader PAGA, negativo = COBRA.
  pnl() resta fees y funding (ambos costos con signo) del P&L bruto.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

TAKER_FEE = 0.0005          # por lado
MAKER_FEE = 0.0002          # por lado
DEFAULT_SLIPPAGE = 0.0002   # por lado
MAX_LEVERAGE = 3
MAINT_MARGIN_RATE = 0.004
FUNDING_HOURS = (0, 8, 16)  # liquidaciones de funding, UTC

# Costo ida y vuelta (2 lados) usado por el laboratorio 1m. El lab no modela funding (horizonte <= 60 min).
ROUND_TRIP_TAKER_PERP = 2 * (TAKER_FEE + DEFAULT_SLIPPAGE)   # 0,0014
ROUND_TRIP_MAKER_PERP = 2 * MAKER_FEE                        # 0,0004


def _side(side: str) -> str:
    s = str(side).upper()
    if s not in ("LONG", "SHORT"):
        raise ValueError(f"side inválido: {side!r}")
    return s


def validate_leverage(leverage: float) -> float:
    lev = float(leverage)
    if not (1 <= lev <= MAX_LEVERAGE):
        raise ValueError(f"apalancamiento {leverage} fuera de rango [1, {MAX_LEVERAGE}]")
    return lev


def fee(notional: float, liquidity: str = "taker") -> float:
    """Comisión de UN lado sobre el nocional."""
    if liquidity == "taker":
        return abs(notional) * TAKER_FEE
    if liquidity == "maker":
        return abs(notional) * MAKER_FEE
    raise ValueError(f"liquidity inválida: {liquidity!r}")


def side_cost_pct(slippage: float = DEFAULT_SLIPPAGE, liquidity: str = "taker") -> float:
    """Costo por lado como fracción del nocional (comisión + slippage)."""
    return (TAKER_FEE if liquidity == "taker" else MAKER_FEE) + slippage


def funding_payment(side: str, notional: float, rate: float) -> float:
    """Costo de funding con signo (positivo = paga). rate > 0: largo paga, corto cobra; rate < 0: al revés."""
    sgn = 1.0 if _side(side) == "LONG" else -1.0
    return sgn * abs(notional) * rate


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def funding_events_between(t_open: datetime, t_close: datetime) -> list[datetime]:
    """Liquidaciones 00:00/08:00/16:00 UTC con t_open < evento <= t_close."""
    a, b = _utc(t_open), _utc(t_close)
    if b <= a:
        return []
    day = a.replace(hour=0, minute=0, second=0, microsecond=0)
    out: list[datetime] = []
    while day <= b:
        for h in FUNDING_HOURS:
            ev = day + timedelta(hours=h)
            if a < ev <= b:
                out.append(ev)
        day += timedelta(days=1)
    return out


def liquidation_price(side: str, entry: float, leverage: float, maint_margin_rate: float = MAINT_MARGIN_RATE) -> float:
    """Precio de liquidación aproximado, margen aislado: LONG entry*(1-1/L+mmr), SHORT entry*(1+1/L-mmr)."""
    lev = validate_leverage(leverage)
    if _side(side) == "LONG":
        return entry * (1 - 1 / lev + maint_margin_rate)
    return entry * (1 + 1 / lev - maint_margin_rate)


def pnl(side: str, entry: float, exit: float, size: float, fees: float = 0.0, funding: float = 0.0) -> float:
    """P&L neto = bruto - fees - funding (funding como costo con signo)."""
    gross = (exit - entry) * size if _side(side) == "LONG" else (entry - exit) * size
    return gross - fees - funding

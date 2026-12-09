"""
Rebote tras capitulación.

Evidencia (scripts/backtest_bounce.py, 21 meses, 13 activos, 39 eventos de mercado independientes):
cuando un activo acumula en 24h una caída de 3 desvíos o más de su volatilidad diaria, comprar al
cierre de esa hora y vender 72h después rindió +3,96% por evento neto de comisión (t=3,4; 72% de
eventos positivos; positivo en las dos mitades del período). La ventaja crece con el tamaño de la
caída y se pierde con la demora: entrando 6h tarde baja a +2,5%, a 12h ya no es significativa.
Los stops ajustados la destruyen (el precio suele seguir cayendo antes de rebotar), así que el
riesgo se controla con tamaño chico, salida por tiempo y un stop de desastre lejano.

Regla
  disparo  : z24 = ln(cierre / cierre de hace 24h) / (σ horaria de 30 días × √24) ≤ z_threshold,
             contando un disparo por activo cada `cooldown_hours`
  entrada  : hasta `fresh_hours` después del disparo
  salida   : `hold_hours` después del DISPARO (no de la entrada), o stop de desastre a
             `stop_sigmas` desvíos diarios, o un objetivo simétrico igual de lejano
  tamaño   : `notional_usd` por operación, hasta `max_positions` abiertas a la vez

Filtro de régimen (E18b, 2026-12-08, knowledge/claude/e18-resultados-20261208.md): solo se dispara si el
activo cerró el último día completo sobre su SMA200 diaria. En 11 altcoins 2018–2024 (fuera de la muestra
original) el rebote a 72h rindió +5,04% sobre la SMA200 (n=142, p=0,0002) y −0,30% debajo (n=181);
en BTC/ETH bajo la SMA200 perdió en 2018, 2022 y 2026. Las dos compras perdedoras del 03/12 fueron bajo la SMA200.

Es una estrategia nueva con pocos eventos: corre en paper para validarse en vivo.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger()

DEFAULTS = {
    "enabled": True,
    "pool": "tactical",
    "z_threshold": -3.0,
    "fresh_hours": 6,
    "hold_hours": 72,
    "cooldown_hours": 72,
    "stop_sigmas": 6.0,
    "notional_usd": 25.0,
    "max_positions": 4,
    "require_above_sma": True,   # E18b: sin rebote bajo la SMA200 diaria
    "sma_days": 200,
    "universe": ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT",
                 "LINK/USDT", "SUI/USDT", "NEAR/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT"],
}
MIN_BARS = 24 * 30 + 24 + 2
TAG = "[bounce]"

# velas de 1h cerradas por símbolo; solo se vuelve a pedir cuando cerró una hora nueva
_candles: dict[str, tuple[pd.Timestamp, pd.Series]] = {}
# cierres diarios cerrados por símbolo; se vuelven a pedir cuando cierra un día nuevo
_daily: dict[str, tuple[pd.Timestamp, pd.Series]] = {}


@dataclass
class BounceSignal:
    z: float                    # desvíos de la caída de 24h en el disparo
    drop_pct: float             # caída de 24h en el disparo, en %
    sigma_day: float            # volatilidad diaria (log) en el disparo
    trigger_at: pd.Timestamp    # cierre de la vela que disparó
    hours_since: int            # horas cerradas desde el disparo


def _px(v: float) -> str:
    return f"{v:,.2f}" if v >= 1 else f"{v:.5f}"


def find_signal(closes: pd.Series, z_threshold: float = -3.0, fresh_hours: int = 6,
                cooldown_hours: int = 72) -> BounceSignal | None:
    """closes: cierres de velas de 1h YA CERRADAS, índice = hora de apertura (UTC), orden ascendente.

    Devuelve el disparo vigente (el más reciente, respetando el cooldown igual que el backtest) solo
    si ocurrió hace `fresh_hours` o menos."""
    if len(closes) < MIN_BARS:
        return None
    lc = np.log(closes.astype(float))
    sigma_day = lc.diff().rolling(720).std() * np.sqrt(24)
    z = (lc.diff(24) / sigma_day).to_numpy()
    n = len(z)
    last = None
    for i in np.nonzero(z <= z_threshold)[0]:
        if last is None or i - last >= cooldown_hours:
            last = int(i)
    if last is None or (n - 1 - last) > fresh_hours:
        return None
    return BounceSignal(
        z=float(z[last]),
        drop_pct=float((np.exp(lc.iloc[last] - lc.iloc[last - 24]) - 1) * 100),
        sigma_day=float(sigma_day.iloc[last]),
        trigger_at=closes.index[last] + pd.Timedelta(hours=1),
        hours_since=n - 1 - last,
    )


def above_sma(daily_closes: pd.Series, as_of: pd.Timestamp, days: int = 200) -> bool | None:
    """¿El último día CERRADO antes de `as_of` cerró en o sobre su SMA de `days` días?

    daily_closes: índice = apertura del día (UTC). Solo cuentan días que terminaron <= as_of.
    None si no hay historia suficiente (el llamador decide: sin dato no se compra)."""
    d = daily_closes[daily_closes.index + pd.Timedelta(days=1) <= as_of]
    if len(d) < days:
        return None
    return bool(float(d.iloc[-1]) >= float(d.iloc[-days:].mean()))


async def _closed_1d(md, symbol: str, now: datetime) -> pd.Series | None:
    """Cierres diarios cerrados (sin el día en formación). Reusa lo bajado hasta que cierra un día nuevo."""
    last_closed_open = pd.Timestamp(now).floor("D") - pd.Timedelta(days=1)
    hit = _daily.get(symbol)
    if hit and hit[0] >= last_closed_open:
        return hit[1]
    rows = await md.fetch_ohlcv(symbol, "1d", 400)
    if not rows:
        return hit[1] if hit else None
    df = pd.DataFrame(rows)
    ts = pd.to_datetime(df["ts"], utc=True)
    closes = pd.Series(pd.to_numeric(df["close"]).to_numpy(), index=ts).sort_index()
    closes = closes[~closes.index.duplicated()]
    closes = closes[closes.index + pd.Timedelta(days=1) <= pd.Timestamp(now)]
    if len(closes):
        _daily[symbol] = (closes.index[-1], closes)
    return closes


async def _closed_1h(md, symbol: str, now: datetime) -> pd.Series | None:
    """Cierres de 1h cerrados. Reusa lo último bajado hasta que cierre una hora nueva."""
    last_closed_open = pd.Timestamp(now).floor("h") - pd.Timedelta(hours=1)
    hit = _candles.get(symbol)
    if hit and hit[0] >= last_closed_open:
        return hit[1]
    rows = await md.fetch_ohlcv(symbol, "1h", 1000)
    if not rows:
        return hit[1] if hit else None
    df = pd.DataFrame(rows)
    ts = pd.to_datetime(df["ts"], utc=True)
    closes = pd.Series(pd.to_numeric(df["close"]).to_numpy(), index=ts).sort_index()
    closes = closes[~closes.index.duplicated()]
    closes = closes[closes.index + pd.Timedelta(hours=1) <= pd.Timestamp(now)]     # sin la vela en formación
    if len(closes):
        _candles[symbol] = (closes.index[-1], closes)
    return closes


async def run(db, md, cfg: dict, now: datetime | None = None, execute=None, equity: float | None = None) -> list[dict]:
    """Busca disparos frescos y abre las posiciones. Devuelve las decisiones creadas."""
    c = {**DEFAULTS, **(cfg or {})}
    if not c["enabled"]:
        return []
    now = now or datetime.now(timezone.utc)
    pool = c["pool"]
    created: list[dict] = []

    positions = await db.select("positions", filters={"pool": pool})
    open_bounce = [p for p in positions if p.get("strategy") == "bounce"]
    held = {p["symbol"] for p in positions}
    slots = int(c["max_positions"]) - len(open_bounce)

    # 1) juntar los disparos frescos
    candidates: list[tuple[str, BounceSignal]] = []
    for symbol in c["universe"]:
        try:
            closes = await _closed_1h(md, symbol, now)
            if closes is None:
                continue
            sig = find_signal(closes, float(c["z_threshold"]), int(c["fresh_hours"]), int(c["cooldown_hours"]))
            if sig is None or symbol in held:
                continue
            if c["require_above_sma"]:
                daily = await _closed_1d(md, symbol, now)
                ok = above_sma(daily, sig.trigger_at, int(c["sma_days"])) if daily is not None else None
                if not ok:
                    log.info("bounce_skipped_regime", symbol=symbol, z=round(sig.z, 2),
                             reason="bajo_sma" if ok is False else "sin_historia_diaria")
                    continue
            candidates.append((symbol, sig))
        except Exception as e:
            log.error("bounce_scan_failed", symbol=symbol, error=str(e))
    if not candidates:
        return []

    # capital libre del pool: lo que no está ya puesto en posiciones abiertas
    if equity is None:
        from src.portfolio.manager import PortfolioManager
        equity = await PortfolioManager().current_equity_pool(pool)
    free = float(equity) - sum(float(p["size_units"]) * float(p["entry_price"]) for p in positions)

    # 2) entrar primero en las caídas más profundas (la ventaja crece con el tamaño de la caída)
    for symbol, sig in sorted(candidates, key=lambda t: t[1].z):
        try:
            exit_at = sig.trigger_at + pd.Timedelta(hours=int(c["hold_hours"]))
            # ¿ya se operó este disparo? (una entrada por disparo, aunque la posición ya se haya cerrado).
            # Una decisión que falló en el broker no cuenta: se reintenta mientras el disparo siga fresco.
            # limit amplio: las decisiones en sombra (score/estrategias) también se guardan en decisions
            recent = await db.select("decisions", filters={"symbol": symbol, "pool": pool}, order_by="-created_at", limit=100)
            if any((d.get("justification") or "").startswith(TAG)
                   and d.get("status") not in ("failed", "blocked")
                   and pd.to_datetime(d["created_at"], utc=True) >= sig.trigger_at - pd.Timedelta(hours=1)
                   for d in recent):
                continue
            if slots <= 0:
                log.info("bounce_skipped_no_slots", symbol=symbol, z=round(sig.z, 2))
                continue
            notional = min(float(c["notional_usd"]), free)
            if notional < 10:
                log.info("bounce_skipped_no_capital", symbol=symbol, free=round(free, 2))
                continue

            ticker = await md.fetch_ticker(symbol)
            price = float(ticker.get("last") or 0)
            if price <= 0:
                continue
            width = float(c["stop_sigmas"]) * sig.sigma_day
            stop, target = price * float(np.exp(-width)), price * float(np.exp(width))
            justification = (
                f"{TAG} Rebote tras capitulación: cayó {abs(sig.drop_pct):.1f}% en 24h ({abs(sig.z):.1f} desvíos de un día normal). "
                f"Disparo {sig.trigger_at:%d-%m %H:%M} UTC, entrada {sig.hours_since}h después. "
                f"Salida por tiempo el {exit_at:%d-%m %H:%M} UTC. Sobre su SMA200 diaria. Histórico (E18b, 11 altcoins 2018–2024): +5,0% promedio a 72h, 63% positivos (142 eventos)."
            )
            decision = await db.insert("decisions", {
                "symbol": symbol, "action": "BUY", "score": round(min(99.0, abs(sig.z) * 20), 1), "pool": pool,
                "justification": justification,
                "risks": ["El precio suele seguir cayendo antes de rebotar (mediana −6% en el camino)",
                          "Peores eventos históricos: −8% a −13% a 72h",
                          "Evidencia fuera de muestra con eventos agrupados en fases alcistas: estrategia en validación"],
                "stop_price": stop, "target_price": target,
                "size_units": notional / price, "notional_usd": notional, "entry_price": price,
                "status": "pending", "requires_confirmation": False,
            })
            if execute is None:
                from src.execution.executor import execute_decision as execute
            order = await execute(decision, pool)
            if order is None:
                continue
            await db.update("positions", {"strategy": "bounce", "max_hold_until": exit_at.isoformat()},
                            {"symbol": symbol, "pool": pool})
            await db.insert("alerts", {
                "level": "info", "category": "position",
                "title": f"[rebote] Compra {symbol} tras caída de {abs(sig.drop_pct):.1f}% en 24h",
                "message": (f"{abs(sig.z):.1f} desvíos de un día normal. ${notional:.0f} a ${_px(price)}. "
                            f"Sale por tiempo el {exit_at:%d-%m %H:%M} UTC; stop de desastre ${_px(stop)}."),
                "metadata": {"symbol": symbol, "pool": pool, "strategy": "bounce", "z": round(sig.z, 2)},
            })
            log.info("bounce_entered", symbol=symbol, z=round(sig.z, 2), drop_pct=round(sig.drop_pct, 1),
                     price=price, exit_at=exit_at.isoformat(), hours_since_trigger=sig.hours_since)
            created.append(decision)
            held.add(symbol)
            slots -= 1
            free -= notional
        except Exception as e:
            log.error("bounce_failed", symbol=symbol, error=str(e))
    return created

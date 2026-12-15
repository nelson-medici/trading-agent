"""
Corte automático por drawdown consolidado (config `risk.drawdown.total_kill_pct`, 12 %).

Hasta 2026-12-15 el umbral estaba configurado pero no corría: `RiskGate` no se instanciaba y
`DrawdownTracker` leía el último snapshot de cualquier pool. Este módulo lo implementa sin cambiar
el umbral ni la política:

  equity consolidada = suma del total_equity de TODOS los pools en el mismo snapshot (Savings incluido;
                       las transferencias internas se cancelan).
  capital externo    = suma con signo de capital_events de todos los pools (las transferencias
                       retiro+depósito suman 0; solo cuenta capital que entra o sale del portafolio).
  HWM consolidado    = máx(HWM guardado + flujo externo nuevo, capital externo, equity actual).
                       Se guarda en config `risk.drawdown_consolidated` y solo sube (o se ajusta por flujo).
  DD                 = (HWM − equity) / HWM. Si DD ≥ total_kill_pct → activa el kill switch.

El kill switch bloquea entradas nuevas en todos los modos (executor); los stops/targets siguen.
Reanudar requiere intervención humana (cli / portal), como ya documentaba kill_switch.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional

import structlog

log = structlog.get_logger()

STATE_KEY = "risk.drawdown_consolidated"
DEFAULT_KILL_PCT = 0.12


@dataclass(frozen=True)
class GuardResult:
    equity: float
    external_capital: float
    hwm: float
    dd: float
    kill_pct: float
    breach: bool


def external_capital(events: Iterable[dict]) -> float:
    """Capital neto aportado al portafolio: depósitos − retiros de todos los pools."""
    total = 0.0
    for e in events:
        amt = float(e.get("amount_usd") or 0)
        et = e.get("event_type")
        if et == "deposit":
            total += amt
        elif et == "withdrawal":
            total -= amt
    return total


def missing_pools(events: Iterable[dict], pool_equities: dict) -> list[str]:
    """Pools con saldo de capital (≥ 1 centavo) que no están en el snapshot: sumar su capital sin su
    equity dispararía el corte en falso."""
    bal: dict[str, float] = {}
    for e in events:
        amt = float(e.get("amount_usd") or 0)
        sign = 1 if e.get("event_type") == "deposit" else -1 if e.get("event_type") == "withdrawal" else 0
        bal[e.get("pool")] = bal.get(e.get("pool"), 0.0) + sign * amt
    return sorted(str(p) for p, b in bal.items() if abs(b) >= 0.01 and p not in pool_equities)


def evaluate(equity: float, ext_capital: float, state: Optional[dict], kill_pct: float) -> GuardResult:
    """Función pura: HWM consolidado ajustado por flujo externo, DD y si se cruza el umbral."""
    prev_hwm = prev_ext = None
    if isinstance(state, dict):
        try:
            prev_hwm = float(state["hwm"])
            prev_ext = float(state["external_capital"])
        except (KeyError, TypeError, ValueError):
            prev_hwm = prev_ext = None
    base = ext_capital
    if prev_hwm is not None and prev_ext is not None:
        base = max(base, prev_hwm + (ext_capital - prev_ext))
    hwm = max(base, equity)
    dd = (hwm - equity) / hwm if hwm > 0 else 0.0
    dd = max(0.0, dd)
    return GuardResult(equity=equity, external_capital=ext_capital, hwm=hwm, dd=dd,
                       kill_pct=kill_pct, breach=hwm > 0 and dd >= kill_pct)


def needs_persist(state: Optional[dict], res: GuardResult) -> bool:
    """Se escribe solo cuando cambia el HWM o el capital externo (al centavo): evita una fila de
    auditoría de config cada 15 min."""
    if not isinstance(state, dict):
        return True
    try:
        return (round(float(state["hwm"]), 2) != round(res.hwm, 2)
                or round(float(state["external_capital"]), 2) != round(res.external_capital, 2))
    except (KeyError, TypeError, ValueError):
        return True


def kill_pct_from(cfg_value) -> float:
    try:
        v = float((cfg_value or {}).get("total_kill_pct", DEFAULT_KILL_PCT))
        return v if 0 < v < 1 else DEFAULT_KILL_PCT
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_KILL_PCT


async def run_guard(db, pool_equities: dict[str, float], kill_switch=None) -> Optional[GuardResult]:
    """Evalúa el DD consolidado con las equities recién snapshoteadas y activa el kill switch si corresponde.
    No hace nada si falta algún dato (nunca dispara con datos parciales)."""
    from src.portfolio.savings import fetch_all

    if not pool_equities or any(v is None for v in pool_equities.values()):
        log.warning("drawdown_guard_skip", reason="equities incompletas")
        return None
    equity = float(sum(pool_equities.values()))
    events = await fetch_all(db, "capital_events", "id,pool,amount_usd,event_type")
    missing = missing_pools(events, pool_equities)
    if missing:
        log.warning("drawdown_guard_skip", reason="pools con capital sin snapshot", pools=missing)
        return None
    ext = external_capital(events)
    if ext <= 0 or equity <= 0:
        log.warning("drawdown_guard_skip", reason="capital o equity no positivos", ext=ext, equity=equity)
        return None

    rows = await db.select("config", ["key", "value"], {"key": STATE_KEY})
    state = rows[0]["value"] if rows else None
    rows = await db.select("config", ["key", "value"], {"key": "risk.drawdown"})
    kill_pct = kill_pct_from(rows[0]["value"] if rows else None)

    res = evaluate(equity, ext, state, kill_pct)
    if needs_persist(state, res):
        await db.upsert("config", {
            "key": STATE_KEY,
            "value": {"hwm": round(res.hwm, 6), "external_capital": round(ext, 6),
                      "ts": datetime.now(timezone.utc).isoformat()},
            "category": "risk",
            "description": "HWM del corte por drawdown consolidado (lo escribe el motor; no editar a mano)",
        }, on_conflict="key")

    log.info("drawdown_guard", equity=round(equity, 2), hwm=round(res.hwm, 2), dd=round(res.dd * 100, 2),
             kill_pct=kill_pct)
    if res.breach:
        if kill_switch is None:
            from src.core.kill_switch import get_kill_switch
            kill_switch = get_kill_switch()
        await kill_switch.activate(
            f"Drawdown consolidado {res.dd:.2%} ≥ {kill_pct:.0%} (equity {equity:.2f} vs HWM {res.hwm:.2f})",
            None,
        )
    return res

"""
Modo de entrada: qué fuentes de señal pueden abrir posiciones con capital simulado.

Regla (2026-12-09, aprobada por Nelson; LECCIONES 2026-12-08 "cada lección termina en regla"):
una fuente de entradas SIN ventaja validada (desarrollo + holdout/prospectivo, neto de costos) opera en SOMBRA:
la decisión se registra con status='shadow' y se resuelve después, pero no mueve capital.

- Entradas por score (core/tactical/equities): KPI 21,7 % (182/838), 0/13 trades ganadores, −11,05 USD.
- Estrategias de strategies.enabled (donchian, ema_golden_pullback, orb_intraday, silver_bullet): backtest
  preregistrado pendiente, 0/5 trades en vivo (−4,17 USD); E19 refutó reglas TA intradía equivalentes y
  ORB NY quedó refutado.

Default = sombra. Para volver una fuente a 'live' hay que escribirlo explícitamente en config
(pools.<pool>.score_entries = "live" o strategies.enabled.<name>.mode = "live"), lo que exige evidencia.
Rollback: poner "live" en config (sin código ni reinicio).
"""
from __future__ import annotations

LIVE = "live"
SHADOW = "shadow"


def _norm(value) -> str:
    return LIVE if isinstance(value, str) and value.strip().lower() == LIVE else SHADOW


def score_entry_mode(pool_cfg: dict | None) -> str:
    """Modo de las entradas por score del pool. Cualquier valor distinto de 'live' es sombra."""
    return _norm((pool_cfg or {}).get("score_entries", SHADOW))


def strategy_entry_mode(strat_cfg: dict | None) -> str:
    """Modo de una estrategia de strategies.enabled. Cualquier valor distinto de 'live' es sombra."""
    return _norm((strat_cfg or {}).get("mode", SHADOW))


def shadow_note(source: str) -> str:
    return f"SOMBRA: {source} sin ventaja validada; se registra y se resuelve sin capital"

"""
Fear & Greed Index — escala dual.

Fuente: Alternative.me (API pública, sin key).
Transformación: el índice clásico 0-100 se separa en dos escalas:
  - Miedo (rojo):  0 = calma → 100 = pánico total
  - Codicia (verde): 0 = neutral → 100 = euforia total
Cuando el índice clásico es 50, ambas escalas están en 0 (neutral).

Uso: contexto de mercado para decisiones de entrada/salida.
Históricamente los pisos de precio coinciden con miedo extremo (>80).
"""
from __future__ import annotations

import structlog
import httpx
from datetime import datetime, timezone
from dataclasses import dataclass

log = structlog.get_logger()

API_URL = "https://api.alternative.me/fng/?limit=1&format=json"


@dataclass
class FearGreedDual:
    classic_value: int        # 0-100 original
    classic_label: str        # "Extreme Fear", "Fear", etc.
    fear: int                 # 0-100 (rojo)
    greed: int                # 0-100 (verde)
    label: str                # "Miedo extremo", "Neutral", etc.
    timestamp: str            # ISO UTC
    source: str = "alternative.me"

    def to_dict(self) -> dict:
        return {
            "classic_value": self.classic_value,
            "classic_label": self.classic_label,
            "fear": self.fear,
            "greed": self.greed,
            "label": self.label,
            "timestamp": self.timestamp,
            "source": self.source,
        }


def _transform(classic: int) -> tuple[int, int, str]:
    """Convierte el índice clásico 0-100 a escala dual fear/greed."""
    if classic <= 50:
        fear = 100 - (classic * 2)
        greed = 0
    else:
        fear = 0
        greed = (classic - 50) * 2

    if fear >= 80:
        label = "Miedo extremo"
    elif fear >= 50:
        label = "Miedo"
    elif fear >= 20:
        label = "Miedo leve"
    elif fear > 0:
        label = "Cautela"
    elif greed >= 80:
        label = "Codicia extrema"
    elif greed >= 50:
        label = "Codicia"
    elif greed >= 20:
        label = "Codicia leve"
    elif greed > 0:
        label = "Optimismo"
    else:
        label = "Neutral"

    return fear, greed, label


async def fetch_fear_greed() -> FearGreedDual | None:
    """Consulta la API y devuelve el índice dual. None si falla."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(API_URL)
            resp.raise_for_status()
            data = resp.json()

        entry = data["data"][0]
        classic = int(entry["value"])
        classic_label = entry["value_classification"]
        ts = datetime.fromtimestamp(int(entry["timestamp"]), tz=timezone.utc).isoformat()

        fear, greed, label = _transform(classic)

        result = FearGreedDual(
            classic_value=classic,
            classic_label=classic_label,
            fear=fear,
            greed=greed,
            label=label,
            timestamp=ts,
        )
        log.info("fear_greed_fetched", classic=classic, fear=fear, greed=greed, label=label)
        return result
    except Exception as e:
        log.warning("fear_greed_fetch_failed", error=str(e))
        return None

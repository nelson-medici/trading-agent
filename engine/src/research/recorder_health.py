"""Salud del grabador de microestructura (E17). Lee engine/data/book/_heartbeat.json y avisa si se detuvo.

No toca capital ni archivos versionados. Escribe en `alerts` (category research) solo cuando el grabador está
detenido o sin libro, con un aviso cada 6 h como máximo, para que la sesión diaria/semanal en la nube lo vea.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import structlog

log = structlog.get_logger()

ENGINE = Path(__file__).resolve().parents[2]
HEARTBEAT = ENGINE / "data" / "book" / "_heartbeat.json"
STALE_AFTER_S = 600
ALERT_COOLDOWN_S = 6 * 3600
_last_alert = 0.0


def assess(payload: dict | None, now: float, stale_after_s: float = STALE_AFTER_S) -> tuple[str, str]:
    """('ok'|'stale'|'missing'|'degraded', detalle). Función pura."""
    if not payload:
        return "missing", "no hay heartbeat: el grabador nunca corrió o no escribe en engine/data/book"
    age = now - float(payload.get("ts") or 0)
    if age > stale_after_s:
        return "stale", f"último heartbeat hace {int(age // 60)} min"
    stale = payload.get("stale_books") or []
    if stale:
        return "degraded", f"sin libro reciente en {', '.join(stale)}"
    return "ok", f"{payload.get('rows', 0):,} filas · {payload.get('liquidations', 0):,} liquidaciones · {payload.get('funding_rows', 0):,} filas de funding"


def read_heartbeat(path: Path = HEARTBEAT) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


async def check_and_alert() -> str:
    global _last_alert
    now = time.time()
    state, detail = assess(read_heartbeat(), now)
    if state == "ok":
        log.info("recorder_ok", detail=detail)
        return state
    log.warning("recorder_unhealthy", state=state, detail=detail)
    if now - _last_alert >= ALERT_COOLDOWN_S:
        from src.core.db import get_db
        await get_db().insert("alerts", {
            "level": "warn", "category": "research",
            "title": f"[E17] grabador de microestructura: {state}",
            "message": detail + ". Se relanza solo al abrir el engine (launch-engine.ps1) o con scripts/start-recorder.ps1.",
            "metadata": {"experiment": "E17", "state": state},
        })
        _last_alert = now
    return state

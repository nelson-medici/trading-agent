"""Corrida única automática del backtest preregistrado E13 (entrada escalonada en capitulación BTC/ETH), solo desarrollo.

Patrón de daily_history: un job diferido tras el arranque lanza scripts/backtest_e13_ladder.py en un proceso aparte,
solo si data/e13_dev.json todavía no existe. El script baja las velas 1h de Binance (la nube no llega; la notebook sí),
escribe data/e13_dev.json, data/e13_dev.log y una línea en data/trial_registry.jsonl (ignorado por git)
y una fila en alerts (category research) para las sesiones en la nube. No opera ni toca archivos versionados.
Preregistro: engine/docs/prereg-e13-capitulacion-escalonada-20261207.md
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import structlog

log = structlog.get_logger()

ENGINE = Path(__file__).resolve().parents[2]
RESULT = ENGINE / "data" / "e13_dev.json"
RESULT_LOG = ENGINE / "data" / "e13_dev.log"
RUN_ERR = ENGINE / "data" / "e13_dev.stderr.log"
SCRIPT = ENGINE / "scripts" / "backtest_e13_ladder.py"
TIMEOUT_S = 3 * 3600


def e13_due(result: Path | None = None, script: Path | None = None) -> tuple[bool, str]:
    result, script = result or RESULT, script or SCRIPT
    if result.exists():
        return False, "resultado ya existe"
    if not script.exists():
        return False, "falta el script"
    return True, "ok"


def _run_sync() -> bool:
    try:
        p = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, timeout=TIMEOUT_S, cwd=ENGINE)
    except subprocess.TimeoutExpired:
        log.error("e13_dev_timeout", timeout_s=TIMEOUT_S)
        return False
    if p.returncode != 0:
        RUN_ERR.parent.mkdir(parents=True, exist_ok=True)
        RUN_ERR.write_text(p.stdout + "\n--- stderr ---\n" + p.stderr, encoding="utf-8")
        log.error("e13_dev_failed", code=p.returncode, stderr=p.stderr[-500:])
        return False
    return True


async def run_once_if_due() -> bool:
    due, why = e13_due()
    if not due:
        if why != "resultado ya existe":
            log.warning("e13_dev_skipped", reason=why)
        return False
    log.info("e13_dev_start")
    ok = await asyncio.to_thread(_run_sync)
    log.info("e13_dev_done", ok=ok, result=str(RESULT) if ok else None)
    return ok

"""Velas diarias para los estudios de pisos/techos y corrida única del backtest económico (desarrollo).

Lo ejecuta el engine (job diario 00:50 UTC y un arranque diferido), no hace falta correr nada a mano:
  1. Descarga el diario de Yahoo de los 11 activos del preregistro y deja SYMBOL_1d.pkl en data/daily.
     Equities con auto_adjust=True; se descarta la barra del día en curso (incompleta).
  2. Si todavía no existe data/pivot_econ_dev.json, scikit-learn está instalado y están los 11 archivos,
     corre scripts/backtest_pivot_econ.py en un proceso aparte (período de desarrollo, sin --final) y
     deja el resultado en data/pivot_econ_dev.json y el texto en data/pivot_econ_dev.log.

El holdout (--final) NUNCA lo dispara el engine: se evalúa una sola vez y por decisión explícita.
Preregistro: claude/pivot-economic-prereg-20261203.md
"""
from __future__ import annotations

import asyncio
import importlib.util
import subprocess
import sys
from pathlib import Path

import pandas as pd
import structlog

log = structlog.get_logger()

ENGINE = Path(__file__).resolve().parents[2]
DATA_DIR = ENGINE / "data" / "daily"
RESULT = ENGINE / "data" / "pivot_econ_dev.json"
RESULT_LOG = ENGINE / "data" / "pivot_econ_dev.log"
SCRIPT = ENGINE / "scripts" / "backtest_pivot_econ.py"

CRYPTO = {"BTC-USD": "2014-09-17", "ETH-USD": "2017-11-09", "SOL-USD": "2020-04-10",
          "XRP-USD": "2017-11-09", "DOGE-USD": "2017-11-09", "BNB-USD": "2017-11-09"}
EQUITIES = {"SPY": "1995-01-01", "QQQ": "1999-03-10", "AAPL": "1995-01-01",
            "NVDA": "1999-01-22", "TSLA": "2010-06-29"}
UNIVERSE = {**CRYPTO, **EQUITIES}
BACKTEST_TIMEOUT_S = 3600


def complete_bars(df: pd.DataFrame, now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Solo barras diarias completas: se descarta la del día UTC en curso."""
    today = (now if now is not None else pd.Timestamp.utcnow()).tz_localize(None).normalize()
    return df[df.index < today]


def _download(sym: str, start: str) -> pd.DataFrame:
    import yfinance as yf
    df = yf.download(sym, start=start, auto_adjust=True, progress=False, interval="1d")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df.index = pd.to_datetime(df.index)
    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    return complete_bars(df)


def refresh_sync(out_dir: Path = DATA_DIR) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    got: dict[str, int] = {}
    for sym, start in UNIVERSE.items():
        try:
            df = _download(sym, start)
            if len(df) < 400:
                log.warning("daily_history_short", symbol=sym, rows=len(df))
                continue
            df.to_pickle(out_dir / f"{sym}_1d.pkl")
            got[sym] = len(df)
        except Exception as e:  # un símbolo caído no frena a los demás
            log.error("daily_history_failed", symbol=sym, error=str(e))
    return got


def backtest_due(data_dir: Path = DATA_DIR, result: Path = RESULT, script: Path = SCRIPT) -> tuple[bool, str]:
    if result.exists():
        return False, "resultado ya existe"
    if not script.exists():
        return False, "falta el script"
    if importlib.util.find_spec("sklearn") is None:
        return False, "falta scikit-learn (poetry run python -m pip install scikit-learn)"
    missing = [s for s in UNIVERSE if not (data_dir / f"{s}_1d.pkl").exists()]
    if missing:
        return False, f"faltan datos de {missing}"
    return True, "ok"


def _run_backtest_sync() -> bool:
    cmd = [sys.executable, str(SCRIPT), "--data-dir", str(DATA_DIR), "--out", str(RESULT)]  # sin --final, a propósito
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=BACKTEST_TIMEOUT_S, cwd=ENGINE)
    RESULT_LOG.parent.mkdir(parents=True, exist_ok=True)
    RESULT_LOG.write_text(p.stdout + ("\n--- stderr ---\n" + p.stderr if p.stderr else ""), encoding="utf-8")
    if p.returncode != 0:
        log.error("pivot_econ_dev_failed", code=p.returncode, stderr=p.stderr[-500:])
        return False
    return True


async def refresh_and_maybe_backtest() -> None:
    got = await asyncio.to_thread(refresh_sync)
    log.info("daily_history_refreshed", symbols=len(got), rows={k: v for k, v in list(got.items())[:3]})
    try:  # shadow EMA20/50: registra cruces con las barras diarias recién bajadas (no abre operaciones)
        from src.research.ema_shadow import record_signals
        n_sig = await record_signals()
        log.info("ema_shadow_recorded", signals=n_sig)
    except Exception as e:  # un fallo del shadow no debe frenar el backtest de desarrollo
        log.error("ema_shadow_failed", error=str(e), exc_info=True)
    try:  # shadow E10 (solo registra, nunca opera)
        from src.research.e10_shadow import record_signals as record_e10
        n_e10 = await record_e10()
        log.info("e10_shadow_recorded", signals=n_e10)
    except Exception as e:
        log.error("e10_shadow_failed", error=str(e), exc_info=True)
    due, why = backtest_due()
    if not due:
        if why != "resultado ya existe":
            log.warning("pivot_econ_dev_skipped", reason=why)
        return
    log.info("pivot_econ_dev_start")
    ok = await asyncio.to_thread(_run_backtest_sync)
    log.info("pivot_econ_dev_done", ok=ok, result=str(RESULT) if ok else None)

"""Shadow prospectivo del experimento E12: patrones de velas en 5m/15m (SOLO registra).

Preregistro: engine/docs/prereg-e12-velas-shadow-20261207.md (definiciones vinculantes; cambiarlas = otra variante).
  - 10 patrones (ENGULF, HAMMER/SHOOTING_STAR, MORNING/EVENING_STAR, THREE_SOLDIERS/CROWS, PIN_LOW/PIN_HIGH).
  - t = última vela CERRADA. ATR14 de Wilder en t; exige >= 30 velas previas.
  - Entrada = apertura de t+1; barrera b = ATR[t]; objetivo/stop = entrada ± b; horizonte H = 12 velas;
    si objetivo y stop caen en la misma vela cuenta stop; vencimiento = cierre de t+12.
No opera ni toca capital: escribe en `strategy_signals` (pool "research", metadata.shadow=true), idempotente por
(strategy_name, símbolo, bar_open_time). El informe (scripts/candle_shadow_report.py) resuelve desde velas públicas.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger()

ENGINE = Path(__file__).resolve().parents[2]
PREREG = "engine/docs/prereg-e12-velas-shadow-20261207.md"
START_FILE = ENGINE / "data" / "e12_shadow_start.json"
STRATEGY_PREFIX = "e12_candle_"

SYMBOLS = (
    "BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT",
    "LINK/USDT", "SUI/USDT", "NEAR/USDT", "HYPE/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT",
)
TIMEFRAMES = ("5m", "15m")
TF_MINUTES = {"5m": 5, "15m": 15}
PATTERNS = (
    "ENGULF_BULL", "ENGULF_BEAR", "HAMMER", "SHOOTING_STAR", "MORNING_STAR",
    "EVENING_STAR", "THREE_SOLDIERS", "THREE_CROWS", "PIN_LOW", "PIN_HIGH",
)
ATR_N = 14
MIN_PRIOR_BARS = 30            # velas previas a t para que haya señal
MIN_BARS = MIN_PRIOR_BARS + 1
HORIZON = 12
FETCH_LIMIT = 100
CATCH_UP = 3                   # velas anteriores a la última cerrada que se reevalúan (causal)
COST_TAKER = 0.0020
COST_MAKER = 0.0004


def tf_delta(tf: str) -> timedelta:
    return timedelta(minutes=TF_MINUTES[tf])


def strategy_name(pattern: str, tf: str) -> str:
    return f"{STRATEGY_PREFIX}{pattern}_{tf}".lower()


# ---------------------------------------------------------------- funciones puras

def atr_wilder(df: pd.DataFrame, n: int = ATR_N) -> pd.Series:
    """ATR de Wilder. TR[0] = H-L (sin cierre previo); semilla = media simple de TR[0..n-1] en el índice n-1;
    luego ATR[i] = (ATR[i-1]*(n-1) + TR[i]) / n. NaN antes del índice n-1. Causal: ATR[i] solo usa filas <= i."""
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    m = len(df)
    out = np.full(m, np.nan)
    if m < n:
        return pd.Series(out, index=df.index)
    tr = np.empty(m)
    tr[0] = h[0] - l[0]
    if m > 1:
        pc = c[:-1]
        tr[1:] = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - pc), np.abs(l[1:] - pc)))
    out[n - 1] = tr[:n].mean()
    for i in range(n, m):
        out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return pd.Series(out, index=df.index)


def _hammer_shape(o: float, h: float, l: float, c: float, atr: float) -> bool:
    body, rng = abs(c - o), h - l
    uw, lw = h - max(o, c), min(o, c) - l
    return rng >= 0.5 * atr and lw >= 2 * body and uw <= 0.3 * rng


def _star_shape(o: float, h: float, l: float, c: float, atr: float) -> bool:
    body, rng = abs(c - o), h - l
    uw, lw = h - max(o, c), min(o, c) - l
    return rng >= 0.5 * atr and uw >= 2 * body and lw <= 0.3 * rng


def detect_patterns(df: pd.DataFrame) -> list[dict]:
    """Evalúa SOLO la última fila de `df` (velas cerradas; columnas open/high/low/close/volume; índice = apertura UTC).
    Pura y causal: nada posterior a t. Devuelve [{pattern, direction, atr, close, bar_open_time}]."""
    if len(df) < MIN_BARS:
        return []
    atr = float(atr_wilder(df).iloc[-1])
    if not (math.isfinite(atr) and atr > 0):
        return []
    o = df["open"].to_numpy(float)[-MIN_PRIOR_BARS - 1:]
    h = df["high"].to_numpy(float)[-MIN_PRIOR_BARS - 1:]
    l = df["low"].to_numpy(float)[-MIN_PRIOR_BARS - 1:]
    c = df["close"].to_numpy(float)[-MIN_PRIOR_BARS - 1:]
    if not (np.isfinite(o).all() and np.isfinite(h).all() and np.isfinite(l).all() and np.isfinite(c).all()):
        return []
    # índices relativos al final: -1 = t, -2 = t-1, ...
    body = np.abs(c - o)
    rng = h - l
    bull = c > o
    bear = c < o
    prev5 = c[-2] / c[-7] - 1.0
    hits: list[tuple[str, int]] = []

    if bear[-2] and bull[-1] and o[-1] <= c[-2] and c[-1] >= o[-2] and prev5 < 0:
        hits.append(("ENGULF_BULL", +1))
    if bull[-2] and bear[-1] and o[-1] >= c[-2] and c[-1] <= o[-2] and prev5 > 0:
        hits.append(("ENGULF_BEAR", -1))

    ham = _hammer_shape(o[-1], h[-1], l[-1], c[-1], atr)
    star = _star_shape(o[-1], h[-1], l[-1], c[-1], atr)
    if ham and prev5 < 0:
        hits.append(("HAMMER", +1))
    if star and prev5 > 0:
        hits.append(("SHOOTING_STAR", -1))

    if (bear[-3] and body[-3] >= 0.5 * atr and body[-2] <= 0.3 * body[-3]
            and bull[-1] and c[-1] > (o[-3] + c[-3]) / 2):
        hits.append(("MORNING_STAR", +1))
    if (bull[-3] and body[-3] >= 0.5 * atr and body[-2] <= 0.3 * body[-3]
            and bear[-1] and c[-1] < (o[-3] + c[-3]) / 2):
        hits.append(("EVENING_STAR", -1))

    if (bull[-3:].all() and c[-3] < c[-2] < c[-1]
            and o[-3] <= o[-2] <= c[-3] and o[-2] <= c[-2] and o[-2] <= o[-1] <= c[-2]
            and (body[-3:] >= 0.5 * rng[-3:]).all()):
        hits.append(("THREE_SOLDIERS", +1))
    if (bear[-3:].all() and c[-3] > c[-2] > c[-1]
            and c[-3] <= o[-2] <= o[-3] and c[-2] <= o[-2] and c[-2] <= o[-1] <= o[-2]
            and (body[-3:] >= 0.5 * rng[-3:]).all()):
        hits.append(("THREE_CROWS", -1))

    if ham and l[-1] == l[-20:].min():
        hits.append(("PIN_LOW", +1))
    if star and h[-1] == h[-20:].max():
        hits.append(("PIN_HIGH", -1))

    ts = df.index[-1]
    close = float(c[-1])
    return [{"pattern": p, "direction": d, "atr": atr, "close": close, "bar_open_time": ts} for p, d in hits]


def resolve(entry_open: float, direction: int, b: float, future_df: pd.DataFrame, H: int = HORIZON) -> dict:
    """Resuelve una señal. `future_df` = velas t+1.. (la primera es la de entrada, cuya apertura es `entry_open`).
    Objetivo = entrada + d*b, stop = entrada - d*b; recorre hasta H velas con H/L; misma vela => stop;
    vencimiento al cierre de la vela H. Devuelve dict(outcome +1/-1/0 o None si aún no se puede resolver,
    gross_ret, exit_price, bars = nº de velas usadas)."""
    hi = future_df["high"].to_numpy(float)[:H].tolist()
    lo = future_df["low"].to_numpy(float)[:H].tolist()
    cl = future_df["close"].to_numpy(float)[:H].tolist()
    return resolve_arrays(entry_open, direction, b, hi, lo, cl, H)


def resolve_arrays(entry: float, d: int, b: float, hi, lo, cl, H: int = HORIZON) -> dict:
    target, stop = entry + d * b, entry - d * b
    for k in range(min(H, len(hi))):
        if d > 0:
            hit_s, hit_t = lo[k] <= stop, hi[k] >= target
        else:
            hit_s, hit_t = hi[k] >= stop, lo[k] <= target
        if hit_s:
            return {"outcome": -1, "gross_ret": -b / entry, "exit_price": stop, "bars": k + 1}
        if hit_t:
            return {"outcome": 1, "gross_ret": b / entry, "exit_price": target, "bars": k + 1}
    if len(hi) >= H and H > 0:
        return {"outcome": 0, "gross_ret": d * (cl[H - 1] - entry) / entry, "exit_price": cl[H - 1], "bars": H}
    return {"outcome": None, "gross_ret": None, "exit_price": None, "bars": len(hi)}


def rows_to_df(rows: list[dict]) -> pd.DataFrame:
    """Filas de CryptoMarketData.fetch_ohlcv -> DataFrame con índice = apertura UTC."""
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows)
    df.index = pd.DatetimeIndex(pd.to_datetime(df["ts"], utc=True))
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def closed_only(df: pd.DataFrame, tf: str, now: datetime) -> pd.DataFrame:
    """Descarta la vela en curso: open_time + duración > now."""
    if df.empty:
        return df
    ends = df.index + pd.Timedelta(tf_delta(tf))
    return df[ends <= pd.Timestamp(now)]


def is_late(bar_open: pd.Timestamp, tf: str, now: datetime) -> bool:
    """Registrada después del cierre de la vela t+1 (> 1 vela tarde)."""
    return pd.Timestamp(now) > bar_open + 2 * pd.Timedelta(tf_delta(tf))


# ---------------------------------------------------------------- registrador

def _ensure_start(now: datetime) -> bool:
    """True si es la primera corrida (crea el archivo de inicio)."""
    if START_FILE.exists():
        return False
    START_FILE.parent.mkdir(parents=True, exist_ok=True)
    START_FILE.write_text(json.dumps({"start": now.isoformat(), "prereg": PREREG,
                                      "note": "Desde este instante corre el shadow E12. Solo registra."}, indent=1),
                          encoding="utf-8")
    return True


def _iso(ts: pd.Timestamp) -> str:
    return ts.to_pydatetime().isoformat()


async def record_signals(now: datetime | None = None, *, market=None, db=None) -> int:
    """Registra señales E12 nuevas. `market`/`db` solo para pruebas (por defecto cliente público de Binance y get_db)."""
    now = now or datetime.now(timezone.utc)
    if db is None:
        from src.core.db import get_db
        db = get_db()
    own_market = market is None
    if own_market:
        from src.data.market_crypto import CryptoMarketData
        market = CryptoMarketData()
    first_run = _ensure_start(now)
    n_back = 1 if first_run else CATCH_UP + 1
    created = 0
    try:
        for sym in SYMBOLS:
            try:
                created += await _record_symbol(sym, now, n_back, market, db)
            except Exception as e:  # un símbolo que falla no corta a los demás
                log.warning("e12_shadow_symbol_failed", symbol=sym, error=str(e))
    finally:
        if own_market:
            try:
                await market.close()
            except Exception as e:
                log.warning("e12_shadow_close_failed", error=str(e))
    return created


async def _record_symbol(sym: str, now: datetime, n_back: int, market, db) -> int:
    seen: set | None = None
    created = 0
    for tf in TIMEFRAMES:
        rows = await market.fetch_ohlcv(sym, tf, FETCH_LIMIT)
        df = closed_only(rows_to_df(rows), tf, now)
        if len(df) < MIN_BARS:
            if not rows:
                log.warning("e12_shadow_no_data", symbol=sym, tf=tf)
            continue
        events = []
        for k in range(n_back):
            sub = df.iloc[: len(df) - k]          # causal: solo hasta la vela evaluada
            if len(sub) < MIN_BARS:
                break
            events.extend(detect_patterns(sub))
        if not events:
            continue
        if seen is None:
            existing = await db.select("strategy_signals", filters={"symbol": sym, "pool": "research"},
                                       order_by="-ts", limit=500)
            seen = {(r.get("strategy_name"), r.get("symbol"), (r.get("metadata") or {}).get("bar_open_time"))
                    for r in existing if str(r.get("strategy_name", "")).startswith(STRATEGY_PREFIX)}
        for ev in sorted(events, key=lambda e: (e["bar_open_time"], e["pattern"])):
            name = strategy_name(ev["pattern"], tf)
            bar_iso = _iso(ev["bar_open_time"])
            key = (name, sym, bar_iso)
            if key in seen:
                continue
            d, atr, close = ev["direction"], ev["atr"], ev["close"]
            late = is_late(ev["bar_open_time"], tf, now)
            await db.insert("strategy_signals", {
                "strategy_name": name, "symbol": sym, "pool": "research", "ts": now.isoformat(),
                "action": "BUY" if d > 0 else "SELL", "confidence": 0, "entry_price": close,
                "stop_price": close - d * atr, "target_price": close + d * atr,
                "reasoning": (f"Patrón {ev['pattern']} en vela {tf} abierta {bar_iso}: {'largo' if d > 0 else 'corto'} "
                              f"simulado a la apertura siguiente, barrera ±ATR14 ({atr / close * 100:.2f}%), "
                              f"horizonte {HORIZON} velas. Solo shadow, no opera."),
                "metadata": {"shadow": True, "prereg": PREREG, "pattern": ev["pattern"], "tf": tf,
                             "bar_open_time": bar_iso, "atr": atr, "b_pct": atr / close * 100,
                             "late": late, "registered_at": now.isoformat()},
            })
            seen.add(key)
            created += 1
            log.info("e12_shadow_signal", symbol=sym, tf=tf, pattern=ev["pattern"], bar=bar_iso, late=late)
    return created

"""E18b: el rebote tras capitulación solo dispara con el activo sobre su SMA200 diaria."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from src.strategies import capitulation_bounce as cb

NOW = datetime(2026, 12, 8, 12, 5, tzinfo=timezone.utc)


def _daily(trend: float, n=260):
    idx = pd.date_range(end=pd.Timestamp(NOW).floor("D") - pd.Timedelta(days=1), periods=n, freq="D", tz="UTC")
    return pd.Series(100 * np.exp(trend * np.arange(n)), index=idx)


def test_above_sma_uses_only_closed_days():
    up, down = _daily(0.002), _daily(-0.002)
    as_of = pd.Timestamp(NOW)
    assert cb.above_sma(up, as_of) is True
    assert cb.above_sma(down, as_of) is False
    # un día que todavía no cerró no cuenta, aunque esté cargado
    spiky = pd.concat([down, pd.Series([1e9], index=[pd.Timestamp(NOW).floor("D")])])
    assert cb.above_sma(spiky, as_of) is False
    assert cb.above_sma(up.iloc[-50:], as_of) is None


def _rows(series, tf_hours):
    return [{"ts": t.isoformat(), "open": v, "high": v, "low": v, "close": v, "volume": 1} for t, v in series.items()]


def _hourly_crash():
    n = cb.MIN_BARS + 30
    idx = pd.date_range(end=pd.Timestamp(NOW).floor("h") - pd.Timedelta(hours=1), periods=n, freq="h", tz="UTC")
    rng = np.random.default_rng(1)
    lc = np.cumsum(rng.normal(0, 0.003, n))
    lc[-3:] -= 0.25            # caída abrupta en las últimas horas
    return pd.Series(100 * np.exp(lc), index=idx)


class MD:
    def __init__(self, daily):
        self.daily = daily

    async def fetch_ohlcv(self, symbol, tf, limit, since=None):
        return _rows(_hourly_crash() if tf == "1h" else self.daily, 1)

    async def fetch_ticker(self, symbol):
        return {"last": 80.0}


class DB:
    def __init__(self):
        self.inserted = []

    async def select(self, table, filters=None, order_by=None, limit=None):
        return []

    async def insert(self, table, row):
        self.inserted.append((table, row))
        return row

    async def update(self, *a, **k):
        return None


async def _run(daily):
    cb._candles.clear(); cb._daily.clear()
    db, executed = DB(), []

    async def execute(decision, pool):
        executed.append(decision)
        return {"ok": True}

    cfg = {"universe": ["SOL/USDT"]}
    out = await cb.run(db, MD(daily), cfg, now=NOW, execute=execute, equity=100.0)
    return out, executed


@pytest.mark.asyncio
async def test_bounce_skipped_below_sma200():
    out, executed = await _run(_daily(-0.002))
    assert out == [] and executed == []


@pytest.mark.asyncio
async def test_bounce_fires_above_sma200():
    out, executed = await _run(_daily(0.002))
    assert len(out) == 1 and len(executed) == 1


@pytest.mark.asyncio
async def test_filter_can_be_disabled():
    cb._candles.clear(); cb._daily.clear()
    executed = []

    async def execute(decision, pool):
        executed.append(decision)
        return {"ok": True}

    await cb.run(DB(), MD(_daily(-0.002)), {"universe": ["SOL/USDT"], "require_above_sma": False},
                 now=NOW, execute=execute, equity=100.0)
    assert len(executed) == 1

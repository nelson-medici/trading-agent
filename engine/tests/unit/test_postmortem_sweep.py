from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.learning import postmortem as pm
from src.learning import postmortem_sweep as sw

NOW = datetime.now(timezone.utc)


class FakeDB:
    def __init__(self, trades=None, pms=None, ohlcv=None):
        self.t, self.p, self.o = trades or [], pms or [], ohlcv or []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        return {"trades": self.t, "trade_postmortems": self.p, "ohlcv": self.o}[table]


def trade(i=0, symbol="BTC/USDT", mins_ago=60, dur_min=20, side="LONG", **kw):
    exit_at = NOW - timedelta(minutes=mins_ago)
    d = dict(id=i, symbol=symbol, side=side, entry_price=100.0 + i, exit_price=101.0 + i, pnl_usd=1.0,
             entry_at=(exit_at - timedelta(minutes=dur_min)).isoformat(), exit_at=exit_at.isoformat(),
             pool="tactical", strategy_name="breakout")
    d.update(kw)
    return d


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    async def nosleep(_):
        pass
    monkeypatch.setattr(sw.asyncio, "sleep", nosleep)


@pytest.fixture
def calls(monkeypatch):
    c = []

    async def fake(db, t):
        c.append(t)
        return object()
    monkeypatch.setattr(pm, "run_postmortem", fake)
    return c


async def test_dedupe(calls):
    ts = [trade(1), trade(2)]
    pms = [dict(symbol="BTC/USDT", pool="tactical", actual_entry=101.0, actual_exit=102.0)]
    r = await sw.run_postmortem_sweep(FakeDB(ts, pms))
    assert r["created"] == 1 and r["already_done"] == 1 and len(calls) == 1
    assert calls[0]["entry_price"] == 102.0


async def test_skip_non_usdt(calls):
    r = await sw.run_postmortem_sweep(FakeDB([trade(1, symbol="AAPL"), trade(2)]))
    assert r["skipped_no_data_source"] == 1 and r["created"] == 1


@pytest.mark.parametrize("dur_min,tf", [(20, "1m"), (4 * 24 * 60, "15m"), (15 * 24 * 60, "1h"), (60 * 24, "5m"), (3 * 60, "1m")])
def test_timeframe(dur_min, tf):
    o = NOW - timedelta(minutes=dur_min)
    assert sw.pick_timeframe(o, NOW) == tf


async def test_mapping_and_short(calls):
    await sw.run_postmortem_sweep(FakeDB([trade(1, side="SHORT", dur_min=20)]))
    t = calls[0]
    assert "short" in t["entry_reason"] and t["params"] == {"timeframe": "1m"}
    assert t["opened_at"] and t["closed_at"] and t["pool"] == "tactical"
    await sw.run_postmortem_sweep(FakeDB([trade(2, dur_min=4 * 24 * 60)]))
    assert calls[1]["params"]["timeframe"] == "15m"


async def test_max_per_run_and_order(calls):
    ts = [trade(i, mins_ago=10 + i) for i in range(5)]
    r = await sw.run_postmortem_sweep(FakeDB(ts), max_per_run=2)
    assert r["created"] == 2 and r["candidates"] == 5
    assert [c["entry_price"] for c in calls] == [100.0, 101.0]  # más recientes primero


async def test_exception_isolation(monkeypatch):
    async def fake(db, t):
        if t["entry_price"] == 101.0:
            raise RuntimeError("boom")
        if t["entry_price"] == 102.0:
            return None
        return object()
    monkeypatch.setattr(pm, "run_postmortem", fake)
    ts = [trade(i, mins_ago=10 + i) for i in range(4)]
    r = await sw.run_postmortem_sweep(FakeDB(ts))
    assert r["created"] == 2 and r["failed"] == 2


async def test_lookback(calls):
    ts = [trade(1, mins_ago=60), trade(2, mins_ago=60 * 24 * 10)]
    r = await sw.run_postmortem_sweep(FakeDB(ts), lookback_days=3)
    assert r["candidates"] == 1
    r = await sw.run_postmortem_sweep(FakeDB(ts), lookback_days=None)
    assert r["candidates"] == 2


async def test_postmortem_falls_back_to_binance_when_window_short(monkeypatch):
    opened = NOW - timedelta(minutes=30)
    # ohlcv con filas, pero ninguna en la ventana
    old = [dict(ts=(NOW - timedelta(days=30, minutes=i)).isoformat(), open=1, high=1, low=1, close=1, volume=1)
           for i in range(20)]
    fetched = []
    idx = pd.date_range(opened - timedelta(minutes=30), periods=60, freq="1min", tz="UTC")
    df = pd.DataFrame({"ts": idx, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0})

    async def fake_fetch(symbol, tf, start, end):
        fetched.append((tf, start, end))
        return df
    monkeypatch.setattr(pm, "_fetch_binance_candles", fake_fetch)
    trade_ = dict(symbol="BTC/USDT", pool="core", entry_price=100, exit_price=101, pnl_usd=1,
                  opened_at=opened.isoformat(), closed_at=NOW.isoformat(), entry_reason="long",
                  params={"timeframe": "5m"})
    try:
        await pm.run_postmortem(FakeDB(ohlcv=old), trade_)
    except Exception:
        pass  # el análisis posterior puede necesitar una DB real; solo importa el fallback
    assert fetched and fetched[0][0] == "5m"
    assert fetched[0][1] == opened - 30 * timedelta(minutes=5)

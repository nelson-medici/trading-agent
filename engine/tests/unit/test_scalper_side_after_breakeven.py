"""Regresión 2026-12-08: el lado del trade no debe invertirse cuando el stop pasa la entrada (breakeven).

Antes, _manage_trade deducía el lado con `stop > entry`; tras breakeven un LONG pasaba a tratarse como SHORT
(y viceversa) y se cerraba al instante con el P&L del lado contrario.
"""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.scalper import session
from src.scalper.indicators import merged_params

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


class FakeStore:
    def __init__(self):
        self.updates = []

    async def update_trade(self, tid, upd):
        self.updates.append(upd)


def _df(rows):
    return pd.DataFrame([{"ts": pd.Timestamp(T0 + timedelta(minutes=i)), "open": o, "high": h, "low": l,
                          "close": c, "volume": 1.0} for i, (o, h, l, c) in enumerate(rows)])


def _trade(entry, stop, target, short):
    return {"id": "t1", "symbol": "BTC/USDT", "entry_price": entry, "initial_stop": stop, "stop_price": stop,
            "target_price": target, "high_water": entry, "last_price": entry, "breakeven_moved": False,
            "opened_at": (T0 - timedelta(seconds=30)).isoformat(), "size_units": 1.0}


@pytest.fixture
def closes(monkeypatch):
    calls = []

    async def fake_close(store, sess, trade, exit_price, reason, st, p, now, is_short=False):
        calls.append((reason, exit_price, is_short))
        return None

    monkeypatch.setattr(session, "_close_trade", fake_close)
    return calls


def _params():
    p = merged_params({})
    p.update({"breakeven_at_r": 1.0, "trail_at_r": 99.0, "time_stop_min": 999, "commission_per_side_pct": 0.001})
    return p


@pytest.mark.asyncio
async def test_long_keeps_side_after_breakeven(closes):
    store, p = FakeStore(), _params()
    tr = _trade(100.0, 99.0, 103.0, short=False)
    # vela 0 baja a 99.5 (antes del breakeven), vela 1 sube a 101.2 -> breakeven a 100.2
    df = _df([(100, 100.1, 99.5, 99.8), (99.8, 101.2, 99.8, 101.0)])
    tr = await session._manage_trade(store, {}, tr, df, 101.0, p, {}, T0 + timedelta(minutes=1, seconds=50))
    assert closes == [] and tr["breakeven_moved"] and tr["stop_price"] > 100.0
    # siguiente tick: precio 101.5, la mecha previa de 99.5 no debe cerrar ni invertir el lado
    df2 = _df([(100, 100.1, 99.5, 99.8), (99.8, 101.2, 99.8, 101.0), (101.0, 101.6, 100.9, 101.5)])
    tr = await session._manage_trade(store, {}, tr, df2, 101.5, p, {}, T0 + timedelta(minutes=2, seconds=50))
    assert closes == []
    # y si el precio vuelve al stop de breakeven se cierra como LONG
    await session._manage_trade(store, {}, tr, df2, 100.1, p, {}, T0 + timedelta(minutes=3))
    assert closes == [("breakeven_stop", 100.1, False)]


@pytest.mark.asyncio
async def test_short_keeps_side_after_breakeven(closes):
    store, p = FakeStore(), _params()
    tr = _trade(100.0, 101.0, 97.0, short=True)
    df = _df([(100, 100.5, 99.9, 100.2), (100.2, 100.2, 98.8, 99.0)])
    tr = await session._manage_trade(store, {}, tr, df, 99.0, p, {}, T0 + timedelta(minutes=1, seconds=50))
    assert closes == [] and tr["breakeven_moved"] and tr["stop_price"] < 100.0
    df2 = _df([(100, 100.5, 99.9, 100.2), (100.2, 100.2, 98.8, 99.0), (99.0, 99.1, 98.5, 98.6)])
    tr = await session._manage_trade(store, {}, tr, df2, 98.6, p, {}, T0 + timedelta(minutes=2, seconds=50))
    assert closes == []
    await session._manage_trade(store, {}, tr, df2, 97.0, p, {}, T0 + timedelta(minutes=3))
    assert closes == [("target", 97.0, True)]


def test_trade_is_short_uses_initial_stop():
    assert session._trade_is_short({"entry_price": 100, "initial_stop": 101, "stop_price": 99.8}) is True
    assert session._trade_is_short({"entry_price": 100, "initial_stop": 99, "stop_price": 100.2}) is False
    assert session._trade_is_short({"entry_price": 100, "initial_stop": None, "stop_price": 101}) is True


@pytest.mark.asyncio
async def test_unmoved_stop_still_uses_candle_extremes(closes):
    store, p = FakeStore(), _params()
    tr = _trade(100.0, 99.0, 103.0, short=False)
    df = _df([(100, 100.2, 98.9, 99.5)])  # mecha toca el stop inicial
    await session._manage_trade(store, {}, tr, df, 99.5, p, {}, T0 + timedelta(seconds=50))
    assert closes == [("stop", 99.0, False)]

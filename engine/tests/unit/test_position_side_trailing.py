"""Lado explícito de la posición: un LONG con trailing stop sobre la entrada sigue siendo LONG."""
import asyncio

import pytest

from src.execution.position_side import position_is_short, stop_heuristic_short
from src.orchestrator import jobs


def test_side_field_wins_over_stop():
    trailed_long = {"side": "LONG", "entry_price": 100, "stop_price": 106}
    trailed_short = {"side": "SHORT", "entry_price": 100, "stop_price": 94}
    assert not position_is_short(trailed_long)
    assert position_is_short(trailed_short)


@pytest.mark.parametrize("side", [None, "", "x"])
def test_fallback_heuristic_without_side(side):
    assert position_is_short({"side": side, "entry_price": 100, "stop_price": 105})
    assert not position_is_short({"side": side, "entry_price": 100, "stop_price": 95})
    assert not stop_heuristic_short(None, None)


def test_position_value_trailed_long_is_long():
    p = {"side": "LONG", "size_units": 2, "entry_price": 100, "current_price": 111, "stop_price": 106}
    assert jobs.position_value(p) == 222


class DB:
    def __init__(self):
        self.inserts, self.deletes = [], []

    async def select(self, *a, **k):
        return []

    async def insert(self, table, data):
        self.inserts.append((table, data))
        return data

    async def update(self, *a, **k):
        return []

    async def delete(self, table, filters):
        self.deletes.append((table, filters))


def _close(monkeypatch, position, exit_price):
    db = DB()
    import src.core.db as cdb
    from src.execution import executor
    monkeypatch.setattr(cdb, "get_db", lambda: db)

    async def sell(pos, px, reason, pool, db_config=None):
        return {"state": "FILLED", "avg_fill_price": px, "commission": 0.0}
    monkeypatch.setattr(executor, "execute_sell", sell)
    asyncio.run(jobs._close_paper_position(position, exit_price, "stop"))
    return [d for t, d in db.inserts if t == "trades"][0]


def test_trailed_long_stop_books_profit_as_long(monkeypatch):
    # entrada 100, take-profit parcial hecho, trailing subió el stop a 106; sale por stop a 106
    pos = {"symbol": "SOL/USDT", "pool": "tactical", "side": "LONG", "entry_price": 100.0, "size_units": 1.0,
           "stop_price": 106.0, "target_price": 130.0, "opened_at": "2026-12-15T00:00:00+00:00"}
    t = _close(monkeypatch, pos, 106.0)
    assert t["side"] == "LONG"
    assert t["pnl_pct"] == pytest.approx(0.06)
    assert t["pnl_usd"] > 0


def test_trailed_short_books_profit_as_short(monkeypatch):
    pos = {"symbol": "SOL/USDT", "pool": "tactical", "side": "SHORT", "entry_price": 100.0, "size_units": 1.0,
           "stop_price": 94.0, "target_price": 70.0, "opened_at": "2026-12-15T00:00:00+00:00"}
    t = _close(monkeypatch, pos, 94.0)
    assert t["side"] == "SHORT"
    assert t["pnl_pct"] == pytest.approx(0.06)

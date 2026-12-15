"""Executor: el kill switch bloquea entradas en todos los modos; el simulador interno cobra slippage."""
import asyncio

import pytest

from src.execution import executor as ex


class DB:
    def __init__(self, kill=False):
        self.kill = kill
        self.inserts, self.updates = [], []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        if table == "kill_switch":
            return [{"id": 1, "active": self.kill}]
        return []

    async def insert(self, table, data):
        self.inserts.append((table, data))
        return data

    async def update(self, table, data, filters):
        self.updates.append((table, data, filters))
        return [data]


class Broker:
    def __init__(self):
        self.orders = []

    async def place_order(self, **kw):
        self.orders.append(kw)
        return {"state": "FILLED", "broker_id": "1", "filled_units": kw["size"], "avg_fill_price": 100.0,
                "commission": 0.01}


CFG = {"execution.broker": {"broker": "paper", "slippage_pct": 0.0005}}
DEC = {"id": "d1", "symbol": "BTC/USDT", "size_units": 0.1, "entry_price": 100.0, "notional_usd": 10.0,
       "stop_price": 95.0, "target_price": 110.0}


@pytest.fixture
def env(monkeypatch):
    state = {"db": DB(), "broker": Broker(), "paper": True}
    monkeypatch.setattr(ex, "get_db", lambda: state["db"])

    async def gb(cfg, asset_class="crypto"):
        return state["broker"]
    monkeypatch.setattr(ex, "get_broker", gb)
    monkeypatch.setattr(ex, "is_paper", lambda ac="crypto": state["paper"])
    monkeypatch.setattr(ex, "is_live", lambda ac="crypto": False)
    monkeypatch.setattr(ex, "current_mode", lambda ac="crypto": "paper" if state["paper"] else "binance_testnet")
    return state


def test_paper_buy_pays_slippage(env):
    order = asyncio.run(ex.execute_decision(dict(DEC), "tactical", CFG))
    assert order["avg_fill_price"] == pytest.approx(100.05)
    assert order["commission_paid"] == pytest.approx(0.1 * 100.05 * 0.001)
    pos = [d for t, d in env["db"].inserts if t == "positions"][0]
    assert pos["entry_price"] == pytest.approx(100.05)


def test_paper_sell_receives_less(env):
    fill = asyncio.run(ex.execute_sell({"symbol": "BTC/USDT", "size_units": 0.1}, 100.0, "stop", "tactical", CFG))
    assert fill["avg_fill_price"] == pytest.approx(99.95)
    assert fill["commission"] == pytest.approx(0.1 * 99.95 * 0.001)


def test_paper_add_pays_slippage(env):
    order = asyncio.run(ex.execute_add(dict(DEC), None, "core", CFG))
    assert order["avg_fill_price"] == pytest.approx(100.05)


@pytest.mark.parametrize("paper", [True, False])
def test_kill_blocks_entries_in_every_mode(env, paper):
    env["paper"], env["db"] = paper, DB(kill=True)
    assert asyncio.run(ex.execute_decision(dict(DEC), "tactical", CFG)) is None
    assert asyncio.run(ex.execute_add(dict(DEC), None, "core", CFG)) is None
    assert env["broker"].orders == []
    assert all(u[1]["status"] == "blocked" for u in env["db"].updates)
    assert not [t for t, _ in env["db"].inserts if t in ("orders", "positions")]


def test_kill_does_not_block_exits(env):
    env["db"] = DB(kill=True)
    fill = asyncio.run(ex.execute_sell({"symbol": "BTC/USDT", "size_units": 0.1}, 100.0, "stop", "tactical", CFG))
    assert fill is not None and fill["state"] == "FILLED"


def test_testnet_fill_price_untouched(env):
    env["paper"] = False
    order = asyncio.run(ex.execute_decision(dict(DEC), "tactical", CFG))
    assert order["avg_fill_price"] == 100.0   # el broker externo fija el precio; no se agrega slippage


@pytest.mark.parametrize("cfg,exp", [(None, 0.0005), ({}, 0.0005), ({"execution.broker": {}}, 0.0005),
                                     ({"execution.broker": {"slippage_pct": 0.001}}, 0.001),
                                     ({"execution.broker": {"slippage_pct": -1}}, 0.0),
                                     ({"execution.broker": {"slippage_pct": 0.5}}, 0.01),
                                     ({"execution.broker": {"slippage_pct": "x"}}, 0.0005)])
def test_paper_slippage_from_config(cfg, exp):
    assert ex.paper_slippage(cfg) == exp


def test_paper_short_entry_receives_less(env):
    d = {**DEC, "action": "SELL", "stop_price": 105.0, "target_price": 90.0}
    order = asyncio.run(ex.execute_decision(d, "tactical", CFG))
    assert order["avg_fill_price"] == pytest.approx(99.95)


def test_paper_short_detected_by_stop_without_action(env):
    d = {**DEC, "stop_price": 105.0, "target_price": 90.0}
    order = asyncio.run(ex.execute_decision(d, "tactical", CFG))
    assert order["avg_fill_price"] == pytest.approx(99.95)


def test_paper_short_exit_pays_more(env):
    pos = {"symbol": "BTC/USDT", "size_units": 0.1, "entry_price": 100.0, "stop_price": 105.0}
    fill = asyncio.run(ex.execute_sell(pos, 95.0, "target", "tactical", CFG))
    assert fill["avg_fill_price"] == pytest.approx(95.0 * 1.0005)


def test_short_round_trip_pays_slippage_twice(env):
    d = {**DEC, "action": "SELL", "stop_price": 105.0, "target_price": 90.0}
    entry = asyncio.run(ex.execute_decision(d, "tactical", CFG))["avg_fill_price"]
    pos = {"symbol": "BTC/USDT", "size_units": 0.1, "entry_price": entry, "stop_price": 105.0}
    exit_px = asyncio.run(ex.execute_sell(pos, 100.0, "time", "tactical", CFG))["avg_fill_price"]
    assert (entry - exit_px) / 100.0 == pytest.approx(-0.001, rel=1e-6)   # sin movimiento: pierde 2 × 5 bps


def test_short_entry_writes_side_short(env):
    d = {**DEC, "action": "SELL", "stop_price": 105.0, "target_price": 90.0}
    asyncio.run(ex.execute_decision(d, "tactical", CFG))
    pos = [x for t, x in env["db"].inserts if t == "positions"][0]
    assert pos["side"] == "SHORT"


def test_long_entry_writes_side_long(env):
    asyncio.run(ex.execute_decision(dict(DEC), "tactical", CFG))
    pos = [x for t, x in env["db"].inserts if t == "positions"][0]
    assert pos["side"] == "LONG"


def test_trailed_long_exit_sells_with_long_slippage(env):
    pos = {"symbol": "BTC/USDT", "size_units": 0.1, "entry_price": 100.0, "stop_price": 106.0, "side": "LONG"}
    fill = asyncio.run(ex.execute_sell(pos, 106.0, "stop", "tactical", CFG))
    assert fill["avg_fill_price"] == pytest.approx(106.0 * 0.9995)

"""E26: acumulación escalonada de Core en piso de ciclo."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from src.strategies import core_accum as ca

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)   # miércoles: la semana del lunes 07/12 está en formación


def _weeks(prices, last_open="2026-11-30"):
    idx = pd.date_range(end=pd.Timestamp(last_open, tz="UTC"), periods=len(prices), freq="7D")
    return [{"ts": t.isoformat(), "open": p, "high": p, "low": p, "close": p, "volume": 1} for t, p in zip(idx, prices)]


def _bear(n=300):
    # sube a 100 y cae a 35: DD −65 % y bajo la EMA200 semanal
    up = np.linspace(10, 100, n - 60)
    down = np.linspace(100, 35, 60)
    return list(np.concatenate([up, down]))


def _flat(n=300):
    return list(np.full(n, 100.0))


class MD:
    def __init__(self, prices, last=35.0, forming=None):
        self.rows = _weeks(prices)
        if forming is not None:   # vela de la semana en formación (no debe contar)
            self.rows.append({"ts": "2026-12-07T00:00:00+00:00", "open": forming, "high": forming,
                              "low": forming, "close": forming, "volume": 1})
        self.last = last

    async def fetch_ohlcv(self, symbol, tf, limit, since=None):
        assert tf == "1w"
        return self.rows

    async def fetch_ticker(self, symbol):
        return {"last": self.last}


class DB:
    def __init__(self, positions=None, decisions=None):
        self.positions = positions or []
        self.decisions = decisions or []
        self.inserted, self.updated = [], []

    async def select(self, table, filters=None, order_by=None, limit=None):
        if table == "positions":
            return [p for p in self.positions if all(p.get(k) == v for k, v in (filters or {}).items())]
        if table == "decisions":
            return [d for d in self.decisions if d["symbol"] == filters["symbol"]][:limit]
        return []

    async def select_prefix(self, table, column, prefix, filters=None, order_by=None):
        assert table == "decisions"
        return [d for d in self.decisions if (d.get(column) or "").startswith(prefix)
                and all(d.get(k) == v for k, v in (filters or {}).items() if k in d)]

    async def insert(self, table, row):
        row = {**row, "id": f"id{len(self.inserted)}", "created_at": NOW.isoformat()}
        self.inserted.append((table, row))
        if table == "decisions":
            self.decisions.append(row)
        return row

    async def update(self, table, data, filters):
        self.updated.append((table, data, filters))
        if table == "decisions":
            for d in self.decisions:
                if d.get("id") == filters.get("id"):
                    d.update(data)
        return [data]


def test_weekly_state_drops_forming_week():
    md = MD(_bear(), forming=1000.0)
    st = ca.weekly_state(md.rows, NOW)
    assert st["close"] == pytest.approx(35.0)
    assert st["ath"] == pytest.approx(100.0)
    assert st["dd"] == pytest.approx(-0.65)
    assert st["week_close_at"] == pd.Timestamp("2026-12-07", tz="UTC")
    assert ca.entry_signal(st)


def test_entry_needs_both_drawdown_and_below_ema():
    assert not ca.entry_signal({"dd": -0.40, "close": 1, "ema": 2})
    assert not ca.entry_signal({"dd": -0.60, "close": 3, "ema": 2})
    assert ca.entry_signal({"dd": -0.60, "close": 1, "ema": 2})


def test_exit_rules():
    assert ca.exit_signal({"dd": -0.5, "close": 20}, avg_cost=10) == "accum_target"
    assert ca.exit_signal({"dd": -0.15, "close": 12}, avg_cost=10) == "accum_recovered"
    assert ca.exit_signal({"dd": -0.5, "close": 12}, avg_cost=10) is None


async def test_shadow_by_default_records_without_capital():
    db = DB()
    called = []

    async def ex(*a):
        called.append(a)
        return {"ok": 1}

    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"]}, now=NOW, equity=100, execute_add=ex)
    assert len(out) == 1 and out[0]["status"] == "shadow" and out[0]["action"] == "BUY"
    assert called == []
    # misma semana: no repite
    out2 = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"]}, now=NOW, equity=100, execute_add=ex)
    assert out2 == []


async def test_no_entry_without_drawdown():
    db = DB()
    out = await ca.run(db, MD(_flat(), last=100), {"universe": ["BTC/USDT"], "mode": "live"}, now=NOW, equity=100)
    assert out == []


async def test_live_new_position_then_add():
    db = DB()
    adds = []

    async def ex_add(d, pos, pool):
        adds.append((d, pos))
        return {"ok": 1}

    cfg = {"universe": ["BTC/USDT"], "mode": "live", "tranche_usd": 6}
    out = await ca.run(db, MD(_bear()), cfg, now=NOW, equity=100, execute_add=ex_add)
    assert len(out) == 1 and len(adds) == 1
    d, pos = adds[0]
    assert pos is None and d["strategy_tag"] == "core_accum"     # primera compra: abre la posición etiquetada
    assert d["notional_usd"] == 6 and d["size_units"] == pytest.approx(6 / 35)
    assert 0 < d["stop_price"] < d["entry_price"] < d["target_price"]    # se lee como LONG; nunca se toca

    # semana siguiente con la posición propia abierta → suma tramo
    later = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)
    md = MD(_bear() + [34.0], last=34.0)
    md.rows = _weeks(_bear() + [34.0], last_open="2026-12-07")
    pos = {"symbol": "BTC/USDT", "pool": "core", "strategy": "core_accum", "size_units": 6 / 35, "entry_price": 35.0}
    db.positions = [pos]
    out = await ca.run(db, md, cfg, now=later, equity=100, execute_add=ex_add)
    assert len(out) == 1 and len(adds) == 2 and adds[1][1] is pos


async def test_live_cap_blocks_tranche():
    pos = {"symbol": "ETH/USDT", "pool": "core", "strategy": "core_accum", "size_units": 1.0, "entry_price": 78.0}
    db = DB(positions=[pos])

    async def boom(*a):
        raise AssertionError("no debe ejecutar")

    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"], "mode": "live", "tranche_usd": 6},
                       now=NOW, equity=100, execute_add=boom)
    assert out == []


async def test_live_skips_position_of_other_strategy():
    pos = {"symbol": "BTC/USDT", "pool": "core", "strategy": None, "size_units": 0.1, "entry_price": 50.0}
    db = DB(positions=[pos])

    async def boom(*a):
        raise AssertionError("no debe ejecutar")

    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"], "mode": "live"},
                       now=NOW, equity=100, execute_add=boom)
    assert out == []


async def test_live_exit_closes_on_double():
    # costo medio 15, cierre semanal 35 → ≥ 2×
    pos = {"symbol": "BTC/USDT", "pool": "core", "strategy": "core_accum", "size_units": 1.0, "entry_price": 15.0}
    db = DB(positions=[pos])
    closed = []

    async def close(p, price, reason):
        closed.append((p["symbol"], price, reason))
        db.positions.remove(p)

    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"], "mode": "live"}, now=NOW, equity=100,
                       close_position=close)
    assert closed == [("BTC/USDT", 35.0, "accum_target")]
    assert out[0]["action"] == "SELL" and out[0]["status"] == "executed"


def _own_pos(avg=15.0):
    return {"symbol": "BTC/USDT", "pool": "core", "strategy": "core_accum", "size_units": 1.0, "entry_price": avg}


async def test_live_exit_not_filled_is_failed_and_retried():
    pos = _own_pos()
    db = DB(positions=[pos])
    calls = []

    async def close_fail(p, price, reason):
        calls.append(reason)            # el broker no llenó: la posición sigue abierta

    cfg = {"universe": ["BTC/USDT"], "mode": "live"}
    out = await ca.run(db, MD(_bear()), cfg, now=NOW, equity=100, close_position=close_fail)
    assert out[0]["status"] == "failed"
    out2 = await ca.run(db, MD(_bear()), cfg, now=NOW, equity=100, close_position=close_fail)
    assert len(calls) == 2                # se reintenta en la misma semana
    await ca.run(db, MD(_bear()), cfg, now=NOW, equity=100, close_position=close_fail)
    await ca.run(db, MD(_bear()), cfg, now=NOW, equity=100, close_position=close_fail)
    assert len(calls) == ca.MAX_FAILED_PER_WEEK   # tope de reintentos por semana


@pytest.mark.parametrize("cfg", [{"mode": "shadow"}, {"enabled": False}, {"mode": "live", "enabled": False}])
async def test_rollback_still_exits_live_position(cfg):
    pos = _own_pos()
    db = DB(positions=[pos])
    closed = []

    async def close(p, price, reason):
        closed.append(reason)
        db.positions.remove(p)

    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"], **cfg}, now=NOW, equity=100, close_position=close)
    assert closed == ["accum_target"]
    assert [d["action"] for d in out] == ["SELL"]


async def test_shadow_does_not_stack_on_live_position():
    db = DB(positions=[_own_pos(avg=34.0)])     # sin señal de salida (35 < 68)
    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"], "mode": "shadow"}, now=NOW, equity=100)
    assert out == []


async def test_disabled_without_positions_does_nothing():
    db = DB()
    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"], "enabled": False}, now=NOW, equity=100)
    assert out == [] and db.inserted == []


async def test_shadow_cap_is_simulated():
    t = ca.TAG
    prev = [{"symbol": "BTC/USDT", "pool": "core", "action": "BUY", "status": "shadow", "size_units": 1.0,
             "notional_usd": 39.0, "justification": t, "created_at": f"2026-0{m}-01T00:00:00+00:00"} for m in (6, 7)]
    db = DB(decisions=prev)    # 78 de 80 desplegados en sombra; costo medio 39 → no sale
    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"]}, now=NOW, equity=100)
    assert out == []


async def test_shadow_book_not_hidden_by_other_sources():
    t = ca.TAG
    old = {"symbol": "BTC/USDT", "pool": "core", "action": "BUY", "status": "shadow", "size_units": 1.0,
           "notional_usd": 15.0, "justification": t + " tramo", "created_at": "2026-01-01T00:00:00+00:00"}
    noise = [{"symbol": "BTC/USDT", "pool": "core", "action": "BUY", "status": "shadow", "size_units": 1,
              "notional_usd": 10, "justification": "[score] x", "created_at": "2026-12-01T00:00:00+00:00"}
             for _ in range(500)]
    db = DB(decisions=noise + [old])
    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"]}, now=NOW, equity=100)
    assert len(out) == 1 and out[0]["action"] == "SELL"     # el tramo viejo sigue en el libro (35 ≥ 2×15)


def test_job_and_watch_skip_are_wired():
    import inspect
    from src.orchestrator import jobs, scheduler
    assert inspect.iscoroutinefunction(jobs.run_core_accum)
    assert "jobs.run_core_accum" in inspect.getsource(scheduler)
    src = inspect.getsource(jobs.watch_positions) if hasattr(jobs, "watch_positions") else inspect.getsource(jobs)
    assert 'pos.get("strategy") == "core_accum"' in src


async def test_shadow_exit_uses_shadow_book():
    prev = {"symbol": "BTC/USDT", "action": "BUY", "status": "shadow", "size_units": 1.0, "notional_usd": 15.0,
            "justification": ca.TAG + " tramo", "created_at": "2026-06-01T00:00:00+00:00"}
    db = DB(decisions=[prev])
    out = await ca.run(db, MD(_bear()), {"universe": ["BTC/USDT"]}, now=NOW, equity=100)
    assert len(out) == 1 and out[0]["action"] == "SELL" and out[0]["status"] == "shadow"


def test_shadow_book_resets_after_sell():
    t = ca.TAG
    ds = [
        {"action": "BUY", "status": "shadow", "size_units": 1, "notional_usd": 10, "justification": t, "created_at": "2026-01-01T00:00:00Z"},
        {"action": "SELL", "status": "shadow", "size_units": 1, "notional_usd": 20, "justification": t, "created_at": "2026-02-01T00:00:00Z"},
        {"action": "BUY", "status": "shadow", "size_units": 2, "notional_usd": 8, "justification": t, "created_at": "2026-03-01T00:00:00Z"},
        {"action": "BUY", "status": "executed", "size_units": 5, "notional_usd": 50, "justification": t, "created_at": "2026-03-02T00:00:00Z"},
    ]
    assert ca.shadow_book(ds) == (2.0, 8.0)


async def test_execute_add_averages_entry(monkeypatch):
    from src.execution import executor

    class EDB:
        def __init__(self):
            self.ins, self.upd = [], []

        async def select(self, *a, **k):
            return []

        async def insert(self, t, r):
            self.ins.append((t, r))
            return r

        async def update(self, t, d, f):
            self.upd.append((t, d, f))
            return []

    edb = EDB()

    async def broker(*a, **k):
        return None

    monkeypatch.setattr(executor, "get_db", lambda: edb)
    monkeypatch.setattr(executor, "get_broker", broker)
    monkeypatch.setattr(executor, "is_paper", lambda ac: True)
    monkeypatch.setattr(executor, "is_live", lambda ac: False)
    d = {"id": "d1", "symbol": "BTC/USDT", "size_units": 1.0, "entry_price": 30.0, "notional_usd": 30.0,
         "stop_price": 3e-5, "target_price": 3e7}
    pos = {"symbol": "BTC/USDT", "pool": "core", "size_units": 1.0, "entry_price": 40.0}
    order = await executor.execute_add(d, pos, "core", db_config={"execution.broker": {"slippage_pct": 0}})  # promedio sin slippage
    assert order["commission_paid"] == pytest.approx(0.03)
    upd = [u for u in edb.upd if u[0] == "positions"][0]
    assert upd[1]["size_units"] == pytest.approx(2.0)
    assert upd[1]["entry_price"] == pytest.approx(35.0)


class _EDB:
    def __init__(self):
        self.ins, self.upd = [], []

    async def select(self, *a, **k):
        return []

    async def insert(self, t, r):
        self.ins.append((t, r))
        return r

    async def update(self, t, d, f):
        self.upd.append((t, d, f))
        return []


def _dec():
    return {"id": "d1", "symbol": "BTC/USDT", "size_units": 1.0, "entry_price": 30.0, "notional_usd": 30.0,
            "stop_price": 3e-5, "target_price": 3e7, "strategy_tag": "core_accum"}


async def test_execute_add_opens_tagged_position_with_market_order(monkeypatch):
    from src.execution import executor
    edb, calls = _EDB(), []

    class Broker:
        async def place_order(self, **k):
            calls.append(k)
            return {"broker_id": "b1", "state": "FILLED", "filled_units": 1.0, "avg_fill_price": 31.0, "commission": 0.031}

    async def broker(*a, **k):
        return Broker()

    monkeypatch.setattr(executor, "get_db", lambda: edb)
    monkeypatch.setattr(executor, "get_broker", broker)
    monkeypatch.setattr(executor, "is_paper", lambda ac: False)
    monkeypatch.setattr(executor, "is_live", lambda ac: False)
    order = await executor.execute_add(_dec(), None, "core", db_config={})
    assert calls[0]["limit_price"] is None                     # a mercado
    pos = [r for t, r in edb.ins if t == "positions"][0]
    assert pos["strategy"] == "core_accum" and pos["entry_price"] == 31.0 and pos["size_units"] == 1.0
    assert order["avg_fill_price"] == 31.0


async def test_execute_add_cancels_unfilled(monkeypatch):
    from src.execution import executor
    edb, cancelled = _EDB(), []

    class Broker:
        async def place_order(self, **k):
            return {"broker_id": "b9", "state": "SUBMITTED", "filled_units": 0}

        async def cancel_order(self, bid):
            cancelled.append(bid)

    async def broker(*a, **k):
        return Broker()

    monkeypatch.setattr(executor, "get_db", lambda: edb)
    monkeypatch.setattr(executor, "get_broker", broker)
    monkeypatch.setattr(executor, "is_paper", lambda ac: False)
    monkeypatch.setattr(executor, "is_live", lambda ac: False)
    assert await executor.execute_add(_dec(), None, "core", db_config={}) is None
    assert cancelled == ["b9"]
    assert not [t for t, r in edb.ins if t in ("positions", "orders")]
    assert ("decisions", {"status": "failed", "executed_at": edb.upd[-1][1]["executed_at"]}, {"id": "d1"}) in edb.upd

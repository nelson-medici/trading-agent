"""Corte por drawdown consolidado (risk.drawdown.total_kill_pct) y bloqueo de entradas por kill switch."""
import asyncio

import pytest
from hypothesis import given, settings, strategies as st

from src.risk import drawdown_guard as dg


def run(coro):
    return asyncio.run(coro)


# ---------- evaluate (pura) ----------
def test_first_run_hwm_is_external_capital():
    r = dg.evaluate(357.10, 400.0, None, 0.12)
    assert r.hwm == 400.0
    assert r.dd == pytest.approx(0.10725)
    assert not r.breach


def test_breach_at_threshold():
    r = dg.evaluate(352.0, 400.0, None, 0.12)
    assert r.dd == pytest.approx(0.12)
    assert r.breach


def test_hwm_rises_with_equity_and_is_kept():
    r1 = dg.evaluate(420.0, 400.0, None, 0.12)
    assert r1.hwm == 420.0 and r1.dd == 0
    state = {"hwm": r1.hwm, "external_capital": 400.0}
    r2 = dg.evaluate(365.0, 400.0, state, 0.12)
    assert r2.hwm == 420.0
    assert r2.dd == pytest.approx(55 / 420)
    assert r2.breach


def test_external_deposit_raises_hwm_and_is_not_profit():
    state = {"hwm": 400.0, "external_capital": 400.0}
    # entra 100 de capital externo: el HWM pasa a 500; la equity 455 es DD 9 %, no ganancia
    r = dg.evaluate(455.0, 500.0, state, 0.12)
    assert r.hwm == 500.0
    assert r.dd == pytest.approx(0.09)


def test_external_withdrawal_lowers_hwm():
    state = {"hwm": 400.0, "external_capital": 400.0}
    r = dg.evaluate(300.0, 300.0, state, 0.12)
    assert r.hwm == 300.0 and r.dd == 0 and not r.breach


def test_corrupt_state_falls_back_to_capital():
    r = dg.evaluate(380.0, 400.0, {"hwm": "x"}, 0.12)
    assert r.hwm == 400.0


def test_internal_transfers_cancel_in_external_capital():
    events = [
        {"event_type": "deposit", "amount_usd": 200, "pool": "core"},
        {"event_type": "withdrawal", "amount_usd": 100, "pool": "core"},
        {"event_type": "deposit", "amount_usd": 100, "pool": "tactical"},
        {"event_type": "deposit", "amount_usd": 100, "pool": "scalper"},
        {"event_type": "deposit", "amount_usd": 100, "pool": "equities"},
        {"event_type": "withdrawal", "amount_usd": 0.7216, "pool": "scalper"},
        {"event_type": "deposit", "amount_usd": 0.7216, "pool": "savings"},
    ]
    assert dg.external_capital(events) == pytest.approx(400.0)


@pytest.mark.parametrize("cfg,exp", [(None, 0.12), ({}, 0.12), ({"total_kill_pct": 0.2}, 0.2),
                                     ({"total_kill_pct": 0}, 0.12), ({"total_kill_pct": 5}, 0.12),
                                     ({"total_kill_pct": "x"}, 0.12)])
def test_kill_pct_from(cfg, exp):
    assert dg.kill_pct_from(cfg) == exp


@settings(max_examples=300, deadline=None)
@given(eq=st.floats(1, 10_000), ext=st.floats(1, 10_000), hwm=st.floats(1, 10_000), pext=st.floats(1, 10_000))
def test_properties(eq, ext, hwm, pext):
    r = dg.evaluate(eq, ext, {"hwm": hwm, "external_capital": pext}, 0.12)
    assert r.hwm >= eq and r.hwm >= ext
    assert 0 <= r.dd < 1
    assert r.breach == (r.dd >= 0.12)


def test_needs_persist():
    r = dg.evaluate(357.0, 400.0, {"hwm": 400.0, "external_capital": 400.0}, 0.12)
    assert not dg.needs_persist({"hwm": 400.001, "external_capital": 400.0}, r)
    assert dg.needs_persist(None, r)
    assert dg.needs_persist({"hwm": 390.0, "external_capital": 400.0}, r)


# ---------- run_guard con DB falsa ----------
class _Q:
    def __init__(self, rows):
        self.rows = rows

    def select(self, cols):
        return self

    def order(self, c):
        return self

    def range(self, a, b):
        self._r = (a, b)
        return self

    def execute(self):
        class R:
            pass
        r = R()
        r.data = self.rows[self._r[0]:self._r[1] + 1]
        return r


class FakeDB:
    def __init__(self, events, config=None):
        self.events = events
        self.config = dict(config or {})
        self.upserts = []

        class C:
            def table(_, name):
                assert name == "capital_events"
                return _Q(self.events)
        self.client = C()

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        assert table == "config"
        k = filters["key"]
        return [{"key": k, "value": self.config[k]}] if k in self.config else []

    async def upsert(self, table, data, on_conflict=None):
        self.upserts.append(data)
        self.config[data["key"]] = data["value"]
        return [data]


class FakeKS:
    def __init__(self):
        self.calls = []

    async def activate(self, reason, by=None):
        self.calls.append(reason)


EVENTS = [{"event_type": "deposit", "amount_usd": 100, "id": i, "pool": p}
          for i, p in enumerate(["core", "tactical", "scalper", "equities"])]


def test_run_guard_no_breach_persists_hwm_once():
    db, ks = FakeDB(EVENTS, {"risk.drawdown": {"total_kill_pct": 0.12}}), FakeKS()
    pools = {"core": 96.15, "equities": 98.18, "scalper": 80.32, "tactical": 79.94, "savings": 2.51}
    r = run(dg.run_guard(db, pools, ks))
    assert r.hwm == 400 and not r.breach and ks.calls == []
    assert len(db.upserts) == 1
    run(dg.run_guard(db, pools, ks))
    assert len(db.upserts) == 1   # sin cambio de HWM no vuelve a escribir


def test_run_guard_breach_activates_kill_switch():
    db, ks = FakeDB(EVENTS, {"risk.drawdown": {"total_kill_pct": 0.12}}), FakeKS()
    r = run(dg.run_guard(db, {"core": 90, "tactical": 80, "scalper": 80, "equities": 100}, ks))
    assert r.breach and len(ks.calls) == 1 and "12%" in ks.calls[0]


def test_run_guard_skips_partial_data():
    db, ks = FakeDB(EVENTS), FakeKS()
    assert run(dg.run_guard(db, {"core": 10, "tactical": None}, ks)) is None
    assert run(dg.run_guard(db, {}, ks)) is None
    assert ks.calls == [] and db.upserts == []


def test_run_guard_no_capital_skips():
    db, ks = FakeDB([]), FakeKS()
    assert run(dg.run_guard(db, {"core": 10}, ks)) is None
    assert ks.calls == []


def test_run_guard_skips_when_pool_with_capital_missing():
    db, ks = FakeDB(EVENTS), FakeKS()
    # falta equities (100 de capital): sin el guard daría DD 25 % y dispararía en falso
    assert run(dg.run_guard(db, {"core": 100, "tactical": 100, "scalper": 100}, ks)) is None
    assert ks.calls == []


def test_missing_pools_ignores_zero_balance_and_transfers():
    ev = EVENTS + [{"event_type": "withdrawal", "amount_usd": 0.5, "pool": "core"},
                   {"event_type": "deposit", "amount_usd": 0.5, "pool": "savings"},
                   {"event_type": "deposit", "amount_usd": 10, "pool": "viejo"},
                   {"event_type": "withdrawal", "amount_usd": 10, "pool": "viejo"}]
    have = {"core": 1, "tactical": 1, "scalper": 1, "equities": 1}
    assert dg.missing_pools(ev, have) == ["savings"]
    assert dg.missing_pools(ev, {**have, "savings": 0.5}) == []


def test_position_value_long_and_short():
    from src.orchestrator.jobs import position_value
    long_ = {"size_units": 2, "entry_price": 100, "current_price": 90, "stop_price": 95, "side": "LONG"}
    assert position_value(long_) == 180
    short = {"size_units": 2, "entry_price": 100, "current_price": 90, "stop_price": 105, "side": None}
    assert position_value(short) == 220          # fila sin lado: respaldo por stop; short ganador 200 + 20
    short2 = {"size_units": 2, "entry_price": 100, "current_price": 110, "stop_price": 0, "side": "SHORT"}
    assert position_value(short2) == 180
    nostop = {"size_units": 1, "entry_price": 100, "current_price": None, "stop_price": None}
    assert position_value(nostop) == 100

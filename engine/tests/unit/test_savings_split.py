"""Regla contable de Savings (40 % de la ganancia neta realizada). Sin red ni DB."""
import inspect
import itertools
import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st

from src.portfolio import savings as sv
from src.portfolio.savings import (
    SAVINGS_POOL, adjusted_hwm, flow_adjusted_daily_pnl, parse_split_key, plan_transfers,
    reconcile_savings, replay_hwm, split_amount, split_key,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
POOLS = ["scalper", "core", "tactical", "equities", "futuro_x"]


# ---------- Fake DB en memoria ----------
class _Q:
    def __init__(self, rows):
        self.rows, self._range, self.page_sizes = list(rows), None, []

    def select(self, cols):
        self.cols = None if cols == "*" else cols.split(",")
        return self

    def eq(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) == v]
        return self

    def gt(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) is not None and float(r[c]) > v]
        return self

    def gte(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) is not None and r[c] >= v]
        return self

    def order(self, c, desc=False):
        self.rows.sort(key=lambda r: str(r.get(c)), reverse=desc)
        return self

    def range(self, a, b):
        self._range = (a, b)
        return self

    def execute(self):
        rows = self.rows
        if self._range:
            rows = rows[self._range[0]:self._range[1] + 1]
            if len(rows) > 1000:  # PostgREST corta en 1000
                raise AssertionError("página mayor a 1000")
        class R: pass
        r = R(); r.data = [dict(x) for x in rows]
        return r


class _Client:
    def __init__(self, db):
        self.db = db

    def table(self, name):
        self.db.reads.append(name)
        return _Q(self.db.tables.setdefault(name, []))


class FakeDB:
    def __init__(self, trades=(), events=(), fail_on=None):
        self.tables = {"trades": list(trades), "capital_events": list(events)}
        self.reads, self.inserts, self.fail_on = [], [], fail_on
        self.client = _Client(self)
        self._n = itertools.count()

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        rows = [dict(r) for r in self.tables.get(table, [])
                if all(r.get(k) == v for k, v in (filters or {}).items())]
        return rows[:limit] if limit else rows

    async def upsert(self, table, data, on_conflict=None, ignore_duplicates=False):
        rows = self.tables.setdefault(table, [])
        for r in rows:
            if r.get(on_conflict) == data.get(on_conflict):
                if not ignore_duplicates:
                    r.update(data)
                return [r]
        rows.append(dict(data))
        return [data]

    async def insert(self, table, data):
        rows = data if isinstance(data, list) else [data]
        if self.fail_on and self.fail_on(rows):
            raise RuntimeError("boom")
        self.inserts.append((table, rows))
        for r in rows:
            r = dict(r); r["id"] = f"ev{next(self._n):08d}"
            self.tables.setdefault(table, []).append(r)
        return {}


def mk_trade(i, pool, pnl, exit_at=None, symbol="BTC/USDT"):
    return {"id": f"t{i:06d}", "pool": pool, "pnl_usd": pnl, "symbol": symbol,
            "exit_at": (exit_at or NOW - timedelta(hours=1, minutes=-i)).isoformat()}


def dep(pool, amt, i=0):
    return {"id": f"d{pool}{i}", "pool": pool, "event_type": "deposit", "amount_usd": amt, "notes": ""}


def pool_equity(db, pool):
    """Fórmula de cash de _snapshot_pool sin posiciones."""
    flows = sum((float(e["amount_usd"]) * (1 if e["event_type"] == "deposit" else -1))
                for e in db.tables["capital_events"] if e["pool"] == pool)
    realized = sum(float(t["pnl_usd"]) for t in db.tables["trades"] if t["pool"] == pool)
    return flows + realized


def consolidated(db):
    pools = {e["pool"] for e in db.tables["capital_events"]} | {t["pool"] for t in db.tables["trades"]}
    return sum(pool_equity(db, p) for p in pools)


def net_flow_global(db):
    return sum(float(e["amount_usd"]) * (1 if e["event_type"] == "deposit" else -1)
               for e in db.tables["capital_events"])


# ---------- split_amount ----------
def test_split_40_exacto():
    assert split_amount(100) == Decimal("40.000000")
    assert split_amount("1.234567") == Decimal("0.493827")  # half-even de 0.4938268
    assert split_amount(Decimal("0.0000125")) == Decimal("0.000005")  # 0.000005 exacto


def test_split_half_even():
    # 0.4 * 0.0000125 = 0.000005 ; 0.4*0.00000625=0.0000025 -> half-even a 6 dec = 0.000002
    assert split_amount(Decimal("0.00000625")) == Decimal("0.000002")
    assert split_amount(Decimal("0.00001875")) == Decimal("0.000008")  # 0.0000075 -> 8 (par)


@pytest.mark.parametrize("pnl", [-5, -0.01, 0, 0.0, None, float("nan"), float("inf"), "abc"])
def test_sin_ganancia_no_transfiere(pnl):
    assert split_amount(pnl) == 0


def test_60_queda_en_origen():
    db = FakeDB([mk_trade(1, "tactical", 10.0)], [dep("tactical", 100)])
    before = pool_equity(db, "tactical") ; assert before == 110.0
    import asyncio; asyncio.run(reconcile_savings(db, NOW))
    assert pool_equity(db, "tactical") == pytest.approx(before - 0.40 * 10.0)
    assert pool_equity(db, SAVINGS_POOL) == pytest.approx(4.0)


# ---------- claves ----------
def test_split_key_roundtrip():
    k = split_key("abc-123")
    assert k == "[savings_split v1 trade=abc-123]"
    assert parse_split_key(f"{k} 40% de ganancia") == "abc-123"
    assert parse_split_key("sin marca") is None and parse_split_key(None) is None
    assert parse_split_key("[savings_split v2 trade=x]") is None


# ---------- todos los pools ----------
async def test_todos_los_pools_y_nunca_savings():
    trades = [mk_trade(i, p, 10.0) for i, p in enumerate(POOLS)] + [mk_trade(99, "savings", 50.0)]
    trades += [mk_trade(100, "", 5.0), mk_trade(101, None, 5.0)]
    db = FakeDB(trades, [dep(p, 100) for p in POOLS] + [dep("savings", 0.0001)])
    res = await reconcile_savings(db, NOW)
    assert res["transfers"] == 5 and res["total_usd"] == pytest.approx(20.0)
    assert set(res["by_pool"]) == set(POOLS)
    assert all(v == pytest.approx(4.0) for v in res["by_pool"].values())
    withdrawn = {e["pool"] for e in db.tables["capital_events"] if e["event_type"] == "withdrawal"}
    assert withdrawn == set(POOLS)
    assert not any(parse_split_key(e["notes"]) == "t000099" for e in db.tables["capital_events"])


# ---------- conservación ----------
async def test_conservacion_consolidado():
    trades = [mk_trade(i, POOLS[i % 5], v) for i, v in enumerate([5, -3, 7.5, 0, 12.34, 1.1, -9, 2.2])]
    db = FakeDB(trades, [dep(p, 100) for p in POOLS] + [dep("savings", 10)])
    cons, flow = consolidated(db), net_flow_global(db)
    await reconcile_savings(db, NOW)
    assert consolidated(db) == pytest.approx(cons, abs=1e-9)
    assert net_flow_global(db) == pytest.approx(flow, abs=1e-9)
    assert pool_equity(db, SAVINGS_POOL) == pytest.approx(10 + 0.4 * sum(v for v in [5, 7.5, 12.34, 1.1, 2.2]))


# ---------- idempotencia ----------
async def test_idempotencia_y_reprocesa_solo_nuevos():
    db = FakeDB([mk_trade(1, "core", 10), mk_trade(2, "core", 20)], [dep("core", 100)])
    r1 = await reconcile_savings(db, NOW)
    r2 = await reconcile_savings(db, NOW)
    assert r1["transfers"] == 2 and r2["transfers"] == 0 and len(db.inserts) == 2
    db.tables["trades"].append(mk_trade(3, "core", 5))
    r3 = await reconcile_savings(db, NOW)
    assert r3["transfers"] == 1 and r3["total_usd"] == pytest.approx(2.0)
    assert len(db.inserts) == 3


async def test_trade_con_key_en_notes_se_saltea():
    pre = {"id": "x1", "pool": "savings", "event_type": "deposit", "amount_usd": 4.0,
           "notes": f"{split_key('t000001')} algo"}
    db = FakeDB([mk_trade(1, "core", 10)], [dep("core", 100), pre])
    assert (await reconcile_savings(db, NOW))["transfers"] == 0
    assert db.inserts == []


# ---------- atomicidad / saldo corrido ----------
async def test_atomicidad_y_balance_after():
    db = FakeDB([mk_trade(1, "core", 10), mk_trade(2, "core", 20), mk_trade(3, "tactical", 5)],
                [dep("core", 100), dep("tactical", 50), dep("savings", 1)])
    await reconcile_savings(db, NOW)
    assert len(db.inserts) == 3
    for table, rows in db.inserts:
        assert table == "capital_events" and len(rows) == 2
        assert rows[0]["event_type"] == "withdrawal" and rows[1]["event_type"] == "deposit"
        assert rows[1]["pool"] == "savings" and rows[0]["amount_usd"] == rows[1]["amount_usd"]
        assert all("balance_after_usd" in r and r["balance_after_usd"] is not None for r in rows)
        assert parse_split_key(rows[0]["notes"]) == parse_split_key(rows[1]["notes"]) is not None
    rows = [r for _, rs in db.inserts for r in rs]
    # core: 100-4=96, 96-8=88 ; savings: 1+4=5, 13, 15 ; tactical 50-2=48
    assert [r["balance_after_usd"] for r in rows] == [96, 5, 88, 13, 48, 15]


async def test_fallo_de_insert_sigue_y_reintenta():
    db = FakeDB([mk_trade(1, "core", 10), mk_trade(2, "core", 20)], [dep("core", 100)],
                fail_on=lambda rows: "t000001" in rows[0]["notes"])
    r = await reconcile_savings(db, NOW)
    assert r["transfers"] == 1
    # saldo corrido del segundo no cuenta el fallido: 100 - 8
    assert db.inserts[0][1][0]["balance_after_usd"] == 92
    db.fail_on = None
    r = await reconcile_savings(db, NOW)
    assert r["transfers"] == 1 and parse_split_key(db.inserts[-1][1][0]["notes"]) == "t000001"
    assert (await reconcile_savings(db, NOW))["transfers"] == 0


# ---------- paginación ----------
async def test_paginacion_mas_de_1000():
    n = 2500
    trades = [mk_trade(i, "scalper", 1.0, exit_at=NOW - timedelta(days=3) + timedelta(seconds=i)) for i in range(n)]
    db = FakeDB(trades, [dep("scalper", 1000)])
    rows = await sv.fetch_all(db, "trades", "id,pnl_usd", gt=("pnl_usd", 0))
    assert len(rows) == n
    res = await reconcile_savings(db, NOW)
    assert res["transfers"] == n and res["total_usd"] == pytest.approx(0.4 * n)
    assert len(db.tables["capital_events"]) == 1 + 2 * n
    assert (await reconcile_savings(db, NOW))["transfers"] == 0  # eventos > 1000 también se leen completos


# ---------- backfill ----------
async def test_backfill():
    old = mk_trade(1, "core", 10, exit_at=NOW - timedelta(days=2))
    recent = mk_trade(2, "core", 10, exit_at=NOW - timedelta(minutes=2))
    db = FakeDB([old, recent], [dep("core", 100)])
    await reconcile_savings(db, NOW)
    notes = {parse_split_key(r[0]["notes"]): r for _, r in db.inserts}
    assert all(r["notes"].endswith("· backfill") for r in notes["t000001"])
    assert not any("backfill" in r["notes"] for r in notes["t000002"])


def test_nota_legible():
    plan = plan_transfers([mk_trade(1, "tactical", "3.086418")], [], {"tactical": 10})
    assert plan[0][0]["notes"] == "[savings_split v1 trade=t000001] 40% de ganancia neta 3.086418 de BTC/USDT (tactical) → savings"


# ---------- HWM ----------
def test_flujos_no_generan_drawdown():
    # transferencia/retiro de 100 sobre equity 200: HWM se desplaza, dd = 0, pnl diario = 0
    eq = 100.0
    hwm = adjusted_hwm(200.0, -100.0, eq)
    assert hwm == 100.0 and (hwm - eq) / hwm == 0
    assert flow_adjusted_daily_pnl(eq, 200.0, -100.0) == 0
    # depósito
    assert adjusted_hwm(100.0, 50.0, 150.0) == 150.0
    assert flow_adjusted_daily_pnl(150.0, 100.0, 50.0) == 0
    # sin HWM previo
    assert adjusted_hwm(0.0, 0.0, 42.0) == 42.0


def test_perdida_real_si_genera_drawdown():
    hwm = adjusted_hwm(200.0, 0.0, 180.0)
    assert hwm == 200.0 and (hwm - 180) / hwm == pytest.approx(0.10)
    assert flow_adjusted_daily_pnl(180.0, 200.0, 0.0) == -20.0
    # pérdida + retiro simultáneos: solo la pérdida cuenta
    assert flow_adjusted_daily_pnl(90.0, 200.0, -100.0) == -10.0


def test_replay_hwm_caso_core():
    t = lambda d: datetime(2026, 11, d, 12, tzinfo=timezone.utc)
    events = [(t(20), 200.0), (t(29), -100.0)]
    snaps = [(t(21), 200.0), (t(25), 200.5), (t(28), 199.0), (t(30), 97.59)]
    hwm = replay_hwm(snaps, events)
    assert hwm == pytest.approx(100.5)  # 200.5 - 100
    # con snapshots ~200 exactos
    hwm = replay_hwm([(t(21), 200.0), (t(28), 200.0), (t(30), 97.59)], events)
    assert hwm == 100.0
    dd = (hwm - 97.59) / hwm
    assert dd == pytest.approx(0.0241, abs=1e-4)
    assert replay_hwm([], events) == 0


def test_replay_hwm_acepta_iso_y_sin_eventos():
    assert replay_hwm([("2026-11-21T00:00:00Z", 10.0), ("2026-11-22T00:00:00+00:00", 12.0)], []) == 12.0
    # evento con el mismo ts que el snapshot no se cuenta (ts > ts_s estricto)
    assert replay_hwm([("2026-11-21T00:00:00Z", 50.0)], [("2026-11-21T00:00:00+00:00", -10.0)]) == 50.0


async def test_snapshot_pool_integracion(monkeypatch):
    """_snapshot_pool con DB falsa: un retiro entre snapshots no genera dd ni pnl negativo."""
    from src.orchestrator import jobs
    import src.core.db as coredb

    class SDB(FakeDB):
        async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
            rows = [dict(r) for r in self.tables.get(table, [])
                    if all(r.get(k) == v for k, v in (filters or {}).items())]
            if order_by:
                rows.sort(key=lambda r: r[order_by.lstrip("-")], reverse=order_by.startswith("-"))
            return rows[:limit] if limit else rows

        async def upsert(self, table, data, on_conflict=None, ignore_duplicates=False):
            rows = self.tables.setdefault(table, [])
            for r in rows:
                if r.get(on_conflict) == data.get(on_conflict):
                    r.update(data); return [r]
            rows.append(dict(data)); return [data]

    d = lambda day: datetime(2026, 11, day, 12, tzinfo=timezone.utc).isoformat()
    db = SDB(events=[
        {"id": "a", "pool": "core", "event_type": "deposit", "amount_usd": 200, "performed_at": d(20)},
        {"id": "b", "pool": "core", "event_type": "withdrawal", "amount_usd": 100, "performed_at": d(29)},
    ])
    db.tables["equity_snapshots"] = [
        {"id": "s1", "pool": "core", "ts": d(21), "total_equity_usd": 200.0, "high_water_mark": 200.0}]
    db.tables["trades"] = [{"id": "t1", "pool": "core", "pnl_usd": -2.41}]
    monkeypatch.setattr(coredb, "get_db", lambda: db)
    await jobs._snapshot_pool("core")
    snap = db.tables["equity_snapshots"][-1]
    assert snap["total_equity_usd"] == pytest.approx(97.59)
    assert snap["high_water_mark"] == pytest.approx(100.0)
    assert snap["drawdown_from_hwm_pct"] == pytest.approx(0.0241, abs=1e-4)
    assert snap["daily_pnl_usd"] == pytest.approx(-2.41)
    assert "core" in db.tables["config"][0]["value"]
    # segunda pasada: incremental (ya re-baselineado); sin flujos nuevos
    await jobs._snapshot_pool("core")
    s2 = db.tables["equity_snapshots"][-1]
    assert s2["daily_pnl_usd"] == pytest.approx(0) and s2["high_water_mark"] == pytest.approx(100.0)


# ---------- determinismo ----------
def test_replay_determinista():
    trades = [mk_trade(i, POOLS[i % 5], 1 + i) for i in range(30)]
    a = plan_transfers(trades, [], {})
    b = plan_transfers(list(reversed(trades)), [], {})
    assert a == b
    ids = [parse_split_key(p[0]["notes"]) for p in a]
    keyed = sorted(trades, key=lambda t: (t["exit_at"], t["id"]))
    assert ids == [t["id"] for t in keyed]
    # mismo exit_at: desempata por id
    same = [{**mk_trade(i, "core", 1), "exit_at": NOW.isoformat()} for i in (3, 1, 2)]
    assert [parse_split_key(p[0]["notes"]) for p in plan_transfers(same, [], {})] == ["t000001", "t000002", "t000003"]


# ---------- regresiones de código eliminado ----------
def test_auto_tuner_no_retira_savings():
    from src.learning import auto_tuner
    src = inspect.getsource(auto_tuner)
    assert not hasattr(auto_tuner, "_redistribute_savings")
    assert "_redistribute_savings" not in src
    assert "capital_events" not in src


def test_scalper_sin_split_propio():
    from src.scalper import session, runtime, indicators
    assert not hasattr(runtime.SupabaseStore, "profit_split")
    assert "profit_save_pct" not in indicators.DEFAULTS
    for mod in (session, runtime, indicators):
        s = inspect.getsource(mod)
        assert "profit_split" not in s and "profit_save_pct" not in s and "capital_events" not in s


def test_scheduler_registra_job():
    from src.orchestrator import scheduler
    scheduler.setup_jobs()
    job = scheduler.scheduler.get_job("savings_reconcile")
    assert job is not None and job.trigger.interval == timedelta(minutes=1)
    assert job.max_instances == 1 and job.coalesce is True


# ---------- property ----------
@settings(max_examples=100, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(POOLS),
                          st.floats(min_value=-1000, max_value=1000, allow_nan=False, allow_infinity=False)),
                max_size=40))
def test_property_total_y_consolidado(items):
    import asyncio
    pnls = [round(p, 6) for _, p in items]
    trades = [mk_trade(i, pool, pnl) for i, ((pool, _), pnl) in enumerate(zip(items, pnls))]
    db = FakeDB(trades, [dep(p, 1000) for p in POOLS])
    cons, flow = consolidated(db), net_flow_global(db)
    res = asyncio.run(reconcile_savings(db, NOW))
    expected = 0.40 * sum(p for p in pnls if p > 0)
    n = max(1, len(items))
    assert abs(res["total_usd"] - expected) <= 1e-6 * n
    assert consolidated(db) == pytest.approx(cons, abs=1e-6)
    assert net_flow_global(db) == pytest.approx(flow, abs=1e-9)
    assert asyncio.run(reconcile_savings(db, NOW))["transfers"] == 0

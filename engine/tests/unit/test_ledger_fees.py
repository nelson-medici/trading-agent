"""Ledger con comisión de dos puntas, base neta del split, corte, dedupe y re-baseline. Sin red ni DB."""
import itertools
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from src.portfolio import savings as sv
from src.portfolio.savings import (
    LEDGER_CUTOVER_KEY, ensure_ledger_cutover, entry_commission_from_exit, plan_transfers,
    reconcile_savings, split_amount, split_base,
)
from tests.unit.test_savings_split import FakeDB, NOW, mk_trade

CUT = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
BEFORE = (CUT - timedelta(days=1)).isoformat()
AFTER = (CUT + timedelta(hours=1)).isoformat()


# ---------- helper puro ----------
def test_entry_commission_paper_exacta():
    assert entry_commission_from_exit(0.05, 100, 100) == pytest.approx(0.05)
    assert entry_commission_from_exit(0.1, 50, 100) == pytest.approx(0.05)


@pytest.mark.parametrize("c,en,ex", [(0.1, 100, 0), (0.1, 100, -1), (0, 100, 100), (-1, 100, 100),
                                     (None, 1, 1), ("x", 1, 1), (0.1, float("nan"), 1), (0.1, 0, 1)])
def test_entry_commission_degenerado_es_cero(c, en, ex):
    assert entry_commission_from_exit(c, en, ex) == 0.0


# ---------- split_base ----------
def legacy(name="core", pnl=0.03, comm=0.05, exit_at=BEFORE):
    return {"id": "t1", "pool": "core", "pnl_usd": pnl, "commission_usd": comm, "entry_price": 100,
            "exit_price": 100, "strategy_name": name, "exit_at": exit_at, "symbol": "X"}


def test_split_base_legada_no_scalper_no_transfiere():
    # bruto 0,08 sobre USD 50, 0,1 % por punta → pnl_usd 0,03; base 0,03 − 0,05 = −0,02
    t = legacy(pnl=0.03, comm=0.05)
    assert split_base(t, CUT) == Decimal("0.03") - Decimal("0.05")
    assert split_amount(split_base(t, CUT)) == 0
    assert plan_transfers([t], [], {}, ledger_cutover=CUT) == []


def test_split_base_legada_scalper_y_posterior():
    assert split_base(legacy(name="scalper_momentum_1m"), CUT) == Decimal("0.03")
    assert split_base(legacy(exit_at=AFTER), CUT) == Decimal("0.03")
    assert split_base(legacy(exit_at=CUT.isoformat()), CUT) == Decimal("0.03")
    assert split_base(legacy(comm=None), CUT) == Decimal("0.03")
    assert split_base(legacy(), None) == Decimal("0.03")


def test_split_base_legada_rentable_y_notas_con_base_neta():
    t = legacy(pnl=1.0, comm=0.1)
    assert split_base(t, CUT) == Decimal("0.9")
    plan = plan_transfers([t], [], {"core": 10}, ledger_cutover=CUT)
    assert plan[0][0]["amount_usd"] == pytest.approx(0.36)
    assert "ganancia neta 0.900000" in plan[0][0]["notes"]


# ---------- ensure_ledger_cutover ----------
async def test_cutover_se_crea_e_idempotente():
    db = FakeDB()
    c1 = await ensure_ledger_cutover(db)
    row = db.tables["config"][0]
    assert row["key"] == LEDGER_CUTOVER_KEY and row["category"] == "accounting"
    c2 = await ensure_ledger_cutover(db)
    assert c1 == c2 and len(db.tables["config"]) == 1


async def test_cutover_no_pisa_valor_existente():
    db = FakeDB()
    db.tables["config"] = [{"key": LEDGER_CUTOVER_KEY, "value": "2026-01-01T00:00:00+00:00",
                            "category": "accounting"}]
    assert await ensure_ledger_cutover(db) == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert db.tables["config"][0]["value"] == "2026-01-01T00:00:00+00:00"


async def test_reconcile_usa_base_legada_y_performed_at():
    db = FakeDB(trades=[
        {**legacy(pnl=0.03, comm=0.05), "id": "tA"},
        {**legacy(pnl=1.0, comm=0.1), "id": "tB"},
    ])
    db.tables["config"] = [{"key": LEDGER_CUTOVER_KEY, "value": CUT.isoformat()}]
    s = await reconcile_savings(db, now=NOW)
    assert s["transfers"] == 1 and s["total_usd"] == pytest.approx(0.36)
    rows = db.tables["capital_events"]
    assert len(rows) == 2 and all(r["performed_at"] == NOW.isoformat() for r in rows)


# ---------- dedupe ----------
def test_plan_dedupe_id_repetido():
    t = mk_trade(1, "core", 10.0)
    plan = plan_transfers([t, dict(t), dict(t)], [], {"core": 100})
    assert len(plan) == 1 and len(plan[0]) == 2
    assert plan[0][0]["balance_after_usd"] == pytest.approx(96.0)


# ---------- _close_paper_position / partial TP ----------
class TradeDB:
    def __init__(self):
        self.inserted, self.n = [], itertools.count()

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        return []

    async def insert(self, table, data):
        self.inserted.append((table, data))
        return {}

    async def update(self, *a, **k):
        return {}

    async def delete(self, *a, **k):
        return {}

    def trades(self):
        return [d for t, d in self.inserted if t == "trades"]


async def test_close_paper_position_graba_ambas_puntas(monkeypatch):
    from src.orchestrator import jobs
    import src.core.db as coredb
    import src.execution.executor as ex
    db = TradeDB()
    monkeypatch.setattr(coredb, "get_db", lambda: db)

    async def fake_sell(pos, price, reason, pool):
        return {"avg_fill_price": 110.0, "commission": 10 * 110.0 * 0.001}
    monkeypatch.setattr(ex, "execute_sell", fake_sell)
    pos = {"symbol": "ETH/USDT", "pool": "core", "entry_price": 100.0, "size_units": 10.0,
           "opened_at": "2026-12-01T00:00:00+00:00", "stop_price": 90.0, "target_price": 130.0}
    await jobs._close_paper_position(pos, 110.0, "target")
    (t,) = db.trades()
    exit_c, entry_c = 1.1, 1.0
    assert t["commission_usd"] == pytest.approx(exit_c + entry_c)
    assert t["pnl_usd"] == pytest.approx(100.0 - exit_c - entry_c)
    alert = [d for tb, d in db.inserted if tb == "alerts"][0]
    assert alert["metadata"]["pnl_usd"] == pytest.approx(100.0)  # semántica del alert intacta


def _patch_watch(monkeypatch, db, price):
    import src.core.db as coredb
    import src.core.config as cc
    import sys
    import types
    monkeypatch.setattr(coredb, "get_db", lambda: db)

    class Cfg:
        def __init__(self, _): pass
        async def refresh(self): pass
        def enabled_pools(self): return ["core"]
        def pool(self, n): return {"asset_class": "crypto"}
    monkeypatch.setattr(cc, "DBConfig", Cfg)

    class MD:
        async def fetch_ticker(self, s): return {"last": price}
        async def close(self): pass
    # módulos falsos: evita importar ccxt/yfinance (no requeridos para este test)
    monkeypatch.setitem(sys.modules, "src.data.market_crypto", types.SimpleNamespace(CryptoMarketData=MD))
    monkeypatch.setitem(sys.modules, "src.data.market_equities",
                        types.SimpleNamespace(EquitiesMarketData=MD, is_equity_symbol=lambda s: False))


async def test_partial_tp_long_graba_ambas_puntas(monkeypatch):
    from src.orchestrator import jobs
    import src.execution.executor as ex
    pos = {"symbol": "ETH/USDT", "pool": "core", "entry_price": 100.0, "size_units": 10.0,
           "opened_at": "2026-12-01T00:00:00+00:00", "stop_price": 95.0, "target_price": 200.0}

    class DB(TradeDB):
        async def select(self, table, *a, **k):
            return [dict(pos)] if table == "positions" else []
    db = DB()
    _patch_watch(monkeypatch, db, 111.0)

    async def fake_sell(p, price, reason, pool):
        return {"avg_fill_price": 111.0, "commission": 5 * 111.0 * 0.001}
    monkeypatch.setattr(ex, "execute_sell", fake_sell)
    await jobs.watch_positions()
    (t,) = db.trades()
    assert t["exit_reason"] == "partial_tp"
    exit_c = 5 * 111.0 * 0.001
    entry_c = exit_c * 100 / 111
    assert t["commission_usd"] == pytest.approx(exit_c + entry_c)
    assert t["pnl_usd"] == pytest.approx(55.0 - exit_c - entry_c)


async def test_partial_tp_short_graba_ambas_puntas(monkeypatch):
    from src.orchestrator import jobs
    pos = {"symbol": "ETH/USDT", "pool": "core", "entry_price": 100.0, "size_units": 10.0,
           "opened_at": "2026-12-01T00:00:00+00:00", "stop_price": 105.0, "target_price": 50.0}

    class DB(TradeDB):
        async def select(self, table, *a, **k):
            return [dict(pos)] if table == "positions" else []
    db = DB()
    _patch_watch(monkeypatch, db, 89.0)
    await jobs.watch_positions()
    (t,) = db.trades()
    exit_c = 5 * 89.0 * 0.001
    entry_c = exit_c * 100 / 89
    assert t["commission_usd"] == pytest.approx(exit_c + entry_c)
    assert t["pnl_usd"] == pytest.approx(55.0 - exit_c - entry_c)


# ---------- snapshot: re-baseline solo tras insert OK; savings siempre ----------
class SnapDB(FakeDB):
    def __init__(self, fail_snapshot=False):
        super().__init__(events=[
            {"id": "a", "pool": "core", "event_type": "deposit", "amount_usd": 200,
             "performed_at": "2026-11-20T12:00:00+00:00"}])
        self.fail_snapshot = fail_snapshot
        self.tables["equity_snapshots"] = [
            {"id": "s1", "pool": "core", "ts": "2026-11-21T12:00:00+00:00",
             "total_equity_usd": 200.0, "high_water_mark": 200.0}]

    async def insert(self, table, data):
        if table == "equity_snapshots" and self.fail_snapshot:
            raise RuntimeError("insert falló")
        return await super().insert(table, data)


def _marked(db):
    return any(r.get("key") == "accounting.hwm_flow_adjusted_v1" for r in db.tables.get("config", []))


async def test_rebaseline_se_marca_solo_tras_insert_exitoso(monkeypatch):
    from src.orchestrator import jobs
    import src.core.db as coredb
    db = SnapDB(fail_snapshot=True)
    monkeypatch.setattr(coredb, "get_db", lambda: db)
    with pytest.raises(RuntimeError):
        await jobs._snapshot_pool("core")
    assert not _marked(db)
    db.fail_snapshot = False  # el próximo ciclo re-baselinea
    await jobs._snapshot_pool("core")
    assert _marked(db) and "core" in db.tables["config"][0]["value"]


async def test_snapshot_equity_siempre_incluye_savings(monkeypatch):
    from src.orchestrator import jobs
    import src.core.db as coredb
    import src.core.config as cc
    seen = []

    class Cfg:
        def __init__(self, _): pass
        async def refresh(self): pass
        def enabled_pools(self): return ["core"]
    monkeypatch.setattr(cc, "DBConfig", Cfg)

    class DB:
        async def select(self, *a, **k):
            raise RuntimeError("lectura falló")
    monkeypatch.setattr(coredb, "get_db", lambda: DB())

    async def fake_snap(pool): seen.append(pool)
    monkeypatch.setattr(jobs, "_snapshot_pool", fake_snap)
    await jobs.snapshot_equity()
    assert {"savings", "scalper", "core"} <= set(seen)

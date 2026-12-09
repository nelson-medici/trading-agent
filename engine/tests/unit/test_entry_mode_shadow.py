"""Entradas sin ventaja validada en sombra: score (core/tactical/equities) y strategies.enabled."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.orchestrator import jobs
from src.risk.entry_mode import LIVE, SHADOW, score_entry_mode, strategy_entry_mode
from src.research import shadow_decisions as sd


# ── modo ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cfg,expected", [
    ({}, SHADOW), (None, SHADOW), ({"score_entries": "live"}, LIVE), ({"score_entries": "LIVE "}, LIVE),
    ({"score_entries": "shadow"}, SHADOW), ({"score_entries": "otra"}, SHADOW), ({"score_entries": True}, SHADOW),
])
def test_score_mode_default_shadow(cfg, expected):
    assert score_entry_mode(cfg) == expected


@pytest.mark.parametrize("cfg,expected", [
    ({"enabled": True}, SHADOW), ({"mode": "live"}, LIVE), ({"mode": "paper"}, SHADOW), (None, SHADOW),
])
def test_strategy_mode_default_shadow(cfg, expected):
    assert strategy_entry_mode(cfg) == expected


# ── fakes ─────────────────────────────────────────────────────────────────────

class FakeDB:
    def __init__(self, tables=None):
        self.tables = {k: list(v) for k, v in (tables or {}).items()}
        self.inserts = []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        rows = [r for r in self.tables.get(table, [])
                if all(r.get(k) == v for k, v in (filters or {}).items())]
        if order_by:
            key = order_by.lstrip("-")
            rows = sorted(rows, key=lambda r: str(r.get(key)), reverse=order_by.startswith("-"))
        return rows[:limit] if limit else rows

    async def insert(self, table, data):
        row = {"id": f"{table}-{len(self.inserts)}", "created_at": datetime.now(timezone.utc).isoformat(), **data}
        self.tables.setdefault(table, []).append(row)
        self.inserts.append((table, row))
        return row

    async def update(self, *a, **k):
        return None


@pytest.fixture
def executed(monkeypatch):
    calls = []

    async def fake_execute(decision, pool):
        calls.append((decision["symbol"], pool))
        return {"id": "o1"}

    import src.execution.executor as ex
    monkeypatch.setattr(ex, "execute_decision", fake_execute)
    return calls


# ── _submit_entry ─────────────────────────────────────────────────────────────

async def test_submit_shadow_does_not_execute(executed):
    db = FakeDB()
    row = await jobs._submit_entry(db, {"symbol": "SOL/USDT", "risks": []}, "tactical", SHADOW, "entrada por score")
    assert row["status"] == "shadow"
    assert any("SOMBRA" in r for r in row["risks"])
    assert executed == []


async def test_submit_live_executes(executed):
    db = FakeDB()
    row = await jobs._submit_entry(db, {"symbol": "SOL/USDT"}, "tactical", LIVE, "x")
    assert row["status"] == "pending"
    assert executed == [("SOL/USDT", "tactical")]


async def test_recent_entry_dedupe():
    now = datetime.now(timezone.utc)
    db = FakeDB({"decisions": [
        {"symbol": "SOL/USDT", "pool": "tactical", "justification": "[donchian_breakout] x", "status": "shadow",
         "created_at": (now - timedelta(hours=1)).isoformat()},
        {"symbol": "ADA/USDT", "pool": "tactical", "justification": "[donchian_breakout] x", "status": "failed",
         "created_at": (now - timedelta(hours=1)).isoformat()},
        {"symbol": "DOT/USDT", "pool": "tactical", "justification": "[donchian_breakout] x", "status": "shadow",
         "created_at": (now - timedelta(hours=5)).isoformat()},
    ]})
    assert await jobs._recent_entry_exists(db, "SOL/USDT", "tactical", "[donchian_breakout]")
    assert not await jobs._recent_entry_exists(db, "SOL/USDT", "tactical", "[orb_intraday]")
    assert not await jobs._recent_entry_exists(db, "ADA/USDT", "tactical", "[donchian_breakout]")
    assert not await jobs._recent_entry_exists(db, "DOT/USDT", "tactical", "[donchian_breakout]")


# ── flujo completo de _evaluate_pool ─────────────────────────────────────────

class FakePortfolio:
    async def current_equity_pool(self, pool):
        return 100.0

    async def current_position_pct_pool(self, symbol, pool):
        return 0.0

    async def has_open_position(self, symbol, pool):
        return False


class FakeCfg:
    def __init__(self, pool_cfg, strategies=None):
        self._pool = pool_cfg
        self._strategies = strategies or {}

    def pool(self, name):
        return self._pool

    def get(self, key, default=None):
        return self._strategies if key == "strategies.enabled" else default

    async def refresh(self):
        return None


def _candles(n=60, price=100.0):
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    return [{"ts": (t0 + timedelta(hours=i)).isoformat(), "open": price, "high": price * 1.01,
             "low": price * 0.99, "close": price, "volume": 1.0, "symbol": "SPY", "timeframe": "1h"}
            for i in range(n)]


def _pool_db():
    return FakeDB({
        "scores": [{"id": "s1", "symbol": "SPY", "pool": "equities", "ts": "2026-12-09T00:00:00+00:00",
                    "state": "CANDIDATE", "score_total": 72.0, "score_technical": 70.0, "indicators_aligned": 4}],
        "features": [{"symbol": "SPY", "ts": "2026-12-09T00:00:00+00:00", "regime": "risk_on", "fear_greed": 50,
                      "rsi": 50, "price_above_sma200": True, "atr": 2.0, "sma_20": 100.0}],
        "ohlcv": _candles(),
    })


@pytest.fixture
def pool_env(monkeypatch, executed):
    import src.portfolio.manager as pm
    import src.patterns.detector as det
    monkeypatch.setattr(pm, "PortfolioManager", FakePortfolio)
    monkeypatch.setattr(det, "detect_fvg", lambda *a, **k: [])
    return executed


POOL = {"universe": ["SPY"], "asset_class": "equities", "timeframe": "1h",
        "risk_limits": {"max_open_positions": 3, "min_position_size_usd": 1, "max_risk_per_trade_pct": 0.02,
                        "max_position_pct": 0.5},
        "stops": {"atr_stop_multiplier": 1.5, "atr_target_multiplier": 3, "min_profit_to_commission_ratio": 1}}


async def test_evaluate_pool_default_is_shadow(monkeypatch, pool_env):
    db = _pool_db()
    import src.core.db as cdb
    monkeypatch.setattr(cdb, "get_db", lambda: db)
    await jobs._evaluate_pool("equities", FakeCfg(dict(POOL)))
    decs = [r for t, r in db.inserts if t == "decisions"]
    assert len(decs) == 1 and decs[0]["status"] == "shadow"
    assert pool_env == []  # sin capital

    # segunda corrida dentro de 4 h: no duplica la sombra
    await jobs._evaluate_pool("equities", FakeCfg(dict(POOL)))
    assert len([r for t, r in db.inserts if t == "decisions"]) == 1


async def test_evaluate_pool_live_only_when_explicit(monkeypatch, pool_env):
    db = _pool_db()
    import src.core.db as cdb
    monkeypatch.setattr(cdb, "get_db", lambda: db)
    await jobs._evaluate_pool("equities", FakeCfg({**POOL, "score_entries": "live"}))
    decs = [r for t, r in db.inserts if t == "decisions"]
    assert len(decs) == 1 and decs[0]["status"] == "pending"
    assert pool_env == [("SPY", "equities")]


# ── flujo completo de evaluate_strategies ────────────────────────────────────

class _Sig:
    def __init__(self, symbol):
        self.strategy_name, self.symbol, self.ts = "fake", symbol, None
        self.action, self.confidence = "BUY", 90
        self.entry_price, self.stop_price, self.target_price = 100.0, 98.0, 106.0
        self.reasoning, self.metadata = "test", {}


class _Strat:
    name = "fake"

    def evaluate(self, df, symbol):
        return _Sig(symbol)


async def _run_strategies(monkeypatch, strat_cfg):
    db = _pool_db()
    import src.core.db as cdb
    import src.core.config as cc
    import src.strategies.registry as reg
    monkeypatch.setattr(cdb, "get_db", lambda: db)
    monkeypatch.setattr(cc, "DBConfig", lambda _db: FakeCfg(dict(POOL), {"fake": strat_cfg}))
    monkeypatch.setattr(reg, "get_strategy", lambda name, params: _Strat())
    await jobs.evaluate_strategies()
    await jobs.evaluate_strategies()  # segunda corrida: la sombra no se duplica
    return [r for t, r in db.inserts if t == "decisions"]


async def test_strategies_default_shadow(monkeypatch, pool_env):
    decs = await _run_strategies(monkeypatch, {"enabled": True, "pools": ["equities"], "min_confidence": 50})
    assert len(decs) == 1 and decs[0]["status"] == "shadow"
    assert decs[0]["justification"].startswith("[fake]")
    assert pool_env == []


async def test_strategies_live_when_explicit(monkeypatch, pool_env):
    decs = await _run_strategies(monkeypatch, {"enabled": True, "pools": ["equities"], "min_confidence": 50,
                                               "mode": "live"})
    assert decs and all(d["status"] == "pending" for d in decs)
    assert pool_env  # ejecutó


# ── resolución de la sombra ───────────────────────────────────────────────────

def _bars(rows, t0):
    return pd.DataFrame([{"ts": t0 + timedelta(hours=i + 1), "high": h, "low": l, "close": c}
                         for i, (h, l, c) in enumerate(rows)])


T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
BUY = {"created_at": T0.isoformat(), "entry_price": 100, "stop_price": 98, "target_price": 104, "action": "BUY"}


def test_resolve_target():
    o = sd.resolve_decision(BUY, _bars([(101, 99.5, 100), (104.5, 100, 104)], T0))
    assert o.exit_reason == "target" and o.net_pct == pytest.approx(0.04 - 0.002)


def test_resolve_stop_first_when_same_bar():
    o = sd.resolve_decision(BUY, _bars([(105, 97, 100)], T0))
    assert o.exit_reason == "stop" and o.net_pct == pytest.approx(-0.02 - 0.002)


def test_resolve_time_exit_and_ignores_bars_before_decision():
    df = _bars([(101, 99, 101)], T0)
    early = pd.DataFrame([{"ts": T0 - timedelta(hours=2), "high": 200, "low": 1, "close": 50}])
    o = sd.resolve_decision(BUY, pd.concat([early, df]), horizon_h=72)
    assert o.exit_reason == "time" and o.net_pct == pytest.approx(0.01 - 0.002)


def test_resolve_short():
    sell = {**BUY, "action": "SELL", "stop_price": 102, "target_price": 96}
    o = sd.resolve_decision(sell, _bars([(100.5, 95.5, 96)], T0))
    assert o.exit_reason == "target" and o.net_pct == pytest.approx(0.04 - 0.002)


def test_resolve_none_without_bars():
    assert sd.resolve_decision(BUY, _bars([], T0).reindex(columns=["ts", "high", "low", "close"])) is None


def test_source_and_summary():
    assert sd.source_of({"justification": "[core] LONG Score 80", "pool": "core"}) == "score:core"
    assert sd.source_of({"justification": "[donchian_breakout] x", "pool": "tactical"}) == "donchian_breakout"
    s = sd.summarize([("a", sd.ShadowOutcome(0.02, "target", 1)), ("a", sd.ShadowOutcome(-0.01, "stop", 1))])
    assert s["a"]["n"] == 2 and s["a"]["wins"] == 1 and s["a"]["pf"] == 2.0 and s["a"]["ev_pct"] == 0.5


async def test_report_only_resolves_finished_horizon():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(hours=100)).replace(minute=0, second=0, microsecond=0)
    db = FakeDB({
        "decisions": [
            {**BUY, "symbol": "SPY", "pool": "equities", "status": "shadow", "justification": "[equities] x",
             "created_at": old.isoformat()},
            {**BUY, "symbol": "SPY", "pool": "equities", "status": "shadow", "justification": "[equities] x",
             "created_at": (now - timedelta(hours=1)).isoformat()},
        ],
        "ohlcv": [{"symbol": "SPY", "timeframe": "1h", "ts": (old + timedelta(hours=1)).isoformat(),
                   "high": 105, "low": 99, "close": 104}],
    })
    summary = await sd.run_shadow_decisions_report(db)
    assert summary["score:equities"]["n"] == 1
    alert = [r for t, r in db.inserts if t == "alerts"][0]
    assert alert["category"] == "research" and alert["metadata"]["pending"] == 1


async def test_report_skips_intraday_and_bad_rows():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(hours=100)).replace(minute=0, second=0, microsecond=0)
    base = {**BUY, "symbol": "SPY", "pool": "equities", "status": "shadow", "created_at": old.isoformat()}
    db = FakeDB({
        "decisions": [
            {**base, "justification": "[orb_ny_open] x"},
            {**base, "justification": "[equities] x", "entry_price": "no-num"},
            {**base, "justification": "[equities] y"},
        ],
        "ohlcv": [{"symbol": "SPY", "timeframe": "1h", "ts": (old + timedelta(hours=1)).isoformat(),
                   "high": 105, "low": 99, "close": 104}],
    })
    summary = await sd.run_shadow_decisions_report(db)
    assert set(summary) == {"score:equities"} and summary["score:equities"]["n"] == 1

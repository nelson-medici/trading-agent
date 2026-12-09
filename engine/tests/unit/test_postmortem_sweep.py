from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.learning import postmortem as pm
from src.learning import postmortem_sweep as sw

NOW = datetime.now(timezone.utc)


class _Q:
    """Imita el builder de supabase-py: pagina como PostgREST (máx. 1000 filas por página)."""
    def __init__(self, rows):
        self.rows, self._gte, self._nn, self._order, self._rng = rows, None, None, None, (0, 999)
        self._eq = []
        self.not_ = self

    def select(self, cols):
        return self

    def is_(self, col, val):
        self._nn = col
        return self

    def eq(self, col, val):
        self._eq.append((col, val))
        return self

    def gte(self, col, val):
        self._gte = (col, val)
        return self

    def order(self, col):
        self._order = col
        return self

    def range(self, a, b):
        self._rng = (a, min(b, a + 999))
        return self

    def execute(self):
        rows = self.rows
        for c, v in self._eq:
            rows = [r for r in rows if r.get(c) == v]
        if self._nn:
            rows = [r for r in rows if r.get(self._nn) is not None]
        if self._gte:
            c, v = self._gte
            rows = [r for r in rows if pd.to_datetime(r[c], utc=True) >= pd.to_datetime(v, utc=True)]
        if self._order:
            rows = sorted(rows, key=lambda r: str(r.get(self._order)))
        return type("R", (), {"data": rows[self._rng[0]:self._rng[1] + 1]})()


class FakeDB:
    def __init__(self, trades=None, pms=None, ohlcv=None, scalper_trades=None, scalper_sessions=None):
        self.t, self.p, self.o = trades or [], pms or [], ohlcv or []
        self.st, self.ss = scalper_trades or [], scalper_sessions or []
        self.client = self
        self.selects = []
        self.inserted = []
        self.insert_error = None

    def table(self, name):
        return _Q({"trades": self.t, "trade_postmortems": self.p, "ohlcv": self.o,
                    "scalper_trades": self.st, "scalper_sessions": self.ss}[name])

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        self.selects.append((table, filters, order_by, limit))
        return {"trades": self.t, "trade_postmortems": self.p, "ohlcv": self.o}[table]

    async def insert(self, table, data):
        if self.insert_error:
            raise self.insert_error
        self.inserted.append((table, data))
        return data


def trade(i=0, symbol="BTC/USDT", mins_ago=60, dur_min=20, side="LONG", **kw):
    exit_at = NOW - timedelta(minutes=mins_ago)
    d = dict(id=f"t{i:05d}", size_units=1.0, symbol=symbol, side=side, entry_price=100.0 + i, exit_price=101.0 + i, pnl_usd=1.0,
             entry_at=(exit_at - timedelta(minutes=dur_min)).isoformat(), exit_at=exit_at.isoformat(),
             pool="tactical", strategy_name="breakout")
    d.update(kw)
    return d


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    sw._FAILED.clear()
    async def nosleep(_):
        pass
    monkeypatch.setattr(sw.asyncio, "sleep", nosleep)


_RES = dict(trade_symbol="X", trade_pool="p", is_win=True, actual_entry=1, actual_exit=2, actual_pnl=1,
            optimal_entry=1, optimal_entry_time="", optimal_exit=2, potential_pnl=1, entry_delay_minutes=0,
            pnl_improvement=0, signals_at_optimal=[], missed_signals=[], pattern_fingerprint={},
            max_favorable_price=2, captured_pct=1, lesson="", suggested_rule=None)


@pytest.fixture
def calls(monkeypatch):
    c = []

    async def fake(db, t):
        c.append(t)
        return pm.PostmortemResult(**{**_RES, "save_status": "saved"})
    monkeypatch.setattr(pm, "run_postmortem", fake)
    return c


async def test_dedupe_by_trade_id(calls):
    ts = [trade(1), trade(2)]
    pms = [dict(trade_id="t00001", symbol="BTC/USDT")]
    r = await sw.run_postmortem_sweep(FakeDB(ts, pms))
    assert r["created"] == 1 and r["already_done"] == 1 and len(calls) == 1
    assert calls[0]["trade_id"] == "t00002" and calls[0]["entry_price"] == 102.0
    assert calls[0]["size_units"] == 1.0 and calls[0]["side"] == "LONG"


async def test_pagination_beyond_1000(calls):
    n = 2500
    ts = [trade(i, mins_ago=10 + i % 1000, symbol="BTC/USDT") for i in range(n)]
    pms = [dict(trade_id=f"t{i:05d}") for i in range(2400)]
    r = await sw.run_postmortem_sweep(FakeDB(ts, pms), lookback_days=None, max_per_run=1000)
    assert r["already_done"] == 2400 and r["created"] == 100 and r["candidates"] == 100
    assert {c["trade_id"] for c in calls} == {f"t{i:05d}" for i in range(2400, 2500)}


async def test_unique_violation_counts_already_done(monkeypatch):
    async def fetch(*a, **k):
        return _df()
    monkeypatch.setattr(pm, "_fetch_binance_candles", fetch)
    db = FakeDB([trade(1)])
    db.insert_error = Exception('duplicate key value violates unique constraint "uq_trade_postmortems_trade_id"')
    r = await sw.run_postmortem_sweep(db)
    assert r["already_done"] == 1 and r["created"] == 0 and r["failed"] == 0


async def test_other_insert_error_counts_failed(monkeypatch):
    async def fetch(*a, **k):
        return _df()
    monkeypatch.setattr(pm, "_fetch_binance_candles", fetch)
    db = FakeDB([trade(1)])
    db.insert_error = Exception("connection reset")
    r = await sw.run_postmortem_sweep(db)
    assert r["failed"] == 1 and r["created"] == 0 and r["already_done"] == 0


async def test_persistent_failure_gives_up_after_3(monkeypatch):
    n = []

    async def fake(db, t):
        n.append(1)
        return None
    monkeypatch.setattr(pm, "run_postmortem", fake)
    db = FakeDB([trade(1)])
    for _ in range(3):
        r = await sw.run_postmortem_sweep(db)
        assert r["failed"] == 1
    r = await sw.run_postmortem_sweep(db)
    assert len(n) == 3 and r["failed"] == 0 and r["skipped_persistent_fail"] == 1 and r["candidates"] == 0


async def test_skip_non_usdt_crypto(calls):
    r = await sw.run_postmortem_sweep(FakeDB([trade(1, symbol="ETH/BTC"), trade(2)]))
    assert r["skipped_no_data_source"] == 1 and r["created"] == 1


async def test_equities_included_with_ingested_timeframe(calls):
    # PM-EQ: META/AMZN 08→09/12 quedaron sin postmortem porque el barrido salteaba todo lo que no era /USDT
    r = await sw.run_postmortem_sweep(FakeDB([trade(1, symbol="AMZN", dur_min=22 * 60), trade(2, symbol="SPY", dur_min=20)]))
    assert r["skipped_no_data_source"] == 0 and r["created"] == 2
    tfs = {c["symbol"]: c["params"]["timeframe"] for c in calls}
    assert tfs == {"AMZN": "15m", "SPY": "15m"}  # nunca 1m/5m: el motor no ingesta esos marcos para acciones


@pytest.mark.parametrize("dur_min,tf", [(20, "15m"), (4 * 24 * 60, "15m"), (15 * 24 * 60, "1h"), (60 * 24 * 60, "1h")])
def test_equity_timeframe(dur_min, tf):
    o = NOW - timedelta(minutes=dur_min)
    assert sw.pick_timeframe(o, NOW, sw._EQUITY_TIMEFRAMES) == tf


@pytest.mark.parametrize("dur_min,tf", [(20, "1m"), (4 * 24 * 60, "15m"), (15 * 24 * 60, "1h"), (60 * 24, "5m"), (3 * 60, "1m")])
def test_timeframe(dur_min, tf):
    o = NOW - timedelta(minutes=dur_min)
    assert sw.pick_timeframe(o, NOW) == tf


async def test_mapping_and_short(calls):
    await sw.run_postmortem_sweep(FakeDB([trade(1, side="SHORT", dur_min=20)]))
    t = calls[0]
    assert t["side"] == "SHORT" and "short" in t["entry_reason"] and t["params"] == {"timeframe": "1m"}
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
        return pm.PostmortemResult(**{**_RES, "save_status": "saved"})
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


def _df(start=None, n=60, freq="1min"):
    start = start or (NOW - timedelta(minutes=60))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"ts": idx, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0})


def _t(**kw):
    d = dict(symbol="BTC/USDT", pool="core", entry_price=100, exit_price=101, pnl_usd=1,
             opened_at=(NOW - timedelta(minutes=30)).isoformat(), closed_at=NOW.isoformat(),
             entry_reason="long", params={"timeframe": "5m"})
    d.update(kw)
    return d


async def test_usdt_goes_straight_to_binance_without_reading_ohlcv(monkeypatch):
    fetched = []

    async def fake_fetch(symbol, tf, start, end):
        fetched.append((tf, start, end))
        return _df(start, freq="5min")
    monkeypatch.setattr(pm, "_fetch_binance_candles", fake_fetch)
    db = FakeDB()
    res = await pm.run_postmortem(db, _t(trade_id="abc"))
    assert res is not None and res.save_status == "saved"
    assert not any(s[0] == "ohlcv" for s in db.selects)
    opened = NOW - timedelta(minutes=30)
    assert fetched[0][0] == "5m" and fetched[0][1] == opened - 30 * timedelta(minutes=5)
    assert db.inserted[0][1]["trade_id"] == "abc"


async def test_non_usdt_uses_ohlcv_desc_and_window(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("no debe ir a Binance")
    monkeypatch.setattr(pm, "_fetch_binance_candles", boom)
    d = _df(NOW - timedelta(minutes=60))
    rows = [dict(ts=r.ts.isoformat(), open=r.open, high=r.high, low=r.low, close=r.close, volume=r.volume)
            for r in d.itertuples()]
    rows += [dict(ts=(NOW - timedelta(days=30, minutes=i)).isoformat(), open=1, high=1, low=1, close=1, volume=1)
             for i in range(20)]
    db = FakeDB(ohlcv=rows)
    res = await pm.run_postmortem(db, _t(symbol="AAPL", params={"timeframe": "1m"}))
    assert res is not None
    t, filters, order_by, limit = db.selects[0]
    assert t == "ohlcv" and order_by == "-ts" and limit == 500


async def test_binance_failure_returns_none(monkeypatch):
    async def fake_fetch(*a, **k):
        return None
    monkeypatch.setattr(pm, "_fetch_binance_candles", fake_fetch)
    assert await pm.run_postmortem(FakeDB(), _t()) is None


async def test_scalper_regression_1m_window_and_size(monkeypatch):
    """trade_data como el de scalper/session.py: sin params ni side -> 1m, ventana -30/+10 min,
    potential_pnl con el size_units real."""
    fetched = []

    async def fake_fetch(symbol, tf, start, end):
        fetched.append((tf, start, end))
        return _df(start, n=80)
    monkeypatch.setattr(pm, "_fetch_binance_candles", fake_fetch)
    opened = NOW - timedelta(minutes=20)
    td = dict(id="scalper-row", symbol="BTC/USDT", size_units=0.5, entry_price=100.0, stop_price=99.0,
              exit_price=100.5, exit_reason="target", pnl_usd=0.2, pnl_pct=0.5, pool="scalper",
              opened_at=opened.isoformat(), closed_at=NOW.isoformat())
    res = await pm.run_postmortem(FakeDB(), td)
    assert fetched[0] == ("1m", opened - timedelta(minutes=30), NOW + timedelta(minutes=10))
    # entry óptimo 99 (low), salida óptima 101 (high): (2*0.5) - (99+101)*0.5*0.002/2
    assert res.potential_pnl == pytest.approx(1.0 - 200 * 0.5 * 0.002 / 2)
    assert res.potential_pnl != pytest.approx((101 - 99) * (80 / 99) - 200 * (80 / 99) * 0.002 / 2)


async def test_is_short_by_side_overrides_text(monkeypatch):
    async def fake_fetch(symbol, tf, start, end):
        return _df(start, freq="5min")
    monkeypatch.setattr(pm, "_fetch_binance_candles", fake_fetch)
    # side LONG con texto "short" -> long
    r1 = await pm.run_postmortem(FakeDB(), _t(side="LONG", entry_reason="short squeeze"))
    assert r1.optimal_entry == 99.0  # long: mínimo de lows
    r2 = await pm.run_postmortem(FakeDB(), _t(side="SHORT", entry_reason="breakout"))
    assert r2.optimal_entry == 101.0  # short: máximo de highs
    r3 = await pm.run_postmortem(FakeDB(), _t(entry_reason="short breakdown"))  # sin side: fallback texto
    assert r3.optimal_entry == 101.0


async def test_binance_fetch_has_timeout(monkeypatch):
    import aiohttp
    seen = {}

    class _Resp:
        status = 200
        async def json(self): return []
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    class _Sess:
        def __init__(self, *a, **kw): seen["timeout"] = kw.get("timeout")
        def get(self, url): return _Resp()
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    monkeypatch.setattr(aiohttp, "ClientSession", _Sess)
    await pm._fetch_binance_candles("BTC/USDT", "1m", NOW - timedelta(hours=1), NOW)
    assert isinstance(seen["timeout"], aiohttp.ClientTimeout) and seen["timeout"].total == 15


def test_jobs_registered_in_scheduler():
    from src.orchestrator import scheduler as sch
    sch.scheduler.remove_all_jobs()
    sch.setup_jobs()
    ids = {j.id for j in sch.scheduler.get_jobs()}
    assert {"postmortem_sweep", "postmortem_backfill_boot"} <= ids
    sweep = sch.scheduler.get_job("postmortem_sweep")
    assert sweep.trigger.interval == timedelta(minutes=30)
    sch.scheduler.remove_all_jobs()


def _scalper_fixture(pool):
    exit_at = NOW - timedelta(minutes=60)
    led = trade(7, strategy_name="scalper_momentum_1m", pool=pool, entry_price=123.45678901,
                exit_at=exit_at.isoformat(), entry_at=(exit_at - timedelta(minutes=3)).isoformat())
    st = [{"id": "s1", "session_id": "sess1", "symbol": "BTC/USDT", "status": "closed", "entry_price": 123.456789012,
           "closed_at": (exit_at + timedelta(seconds=2)).isoformat(), "entry_reason": "momentum breakout RSI 61 vol x3"},
          {"id": "s2", "session_id": "sess2", "symbol": "BTC/USDT", "status": "closed", "entry_price": 999.0,
           "closed_at": exit_at.isoformat(), "entry_reason": "otro"}]
    ss = [{"id": "sess1", "params": {"timeframe": "5m"}}, {"id": "sess2", "params": {"timeframe": "15m"}}]
    return led, st, ss


@pytest.mark.parametrize("pool", ["scalper", "tactical"])
async def test_sweep_enriches_scalper_trade(calls, pool):
    led, st, ss = _scalper_fixture(pool)
    await sw.run_postmortem_sweep(FakeDB([led], scalper_trades=st, scalper_sessions=ss))
    assert len(calls) == 1
    assert calls[0]["entry_reason"] == "momentum breakout RSI 61 vol x3"
    assert calls[0]["params"]["timeframe"] == "5m"
    assert calls[0]["pool"] == pool and calls[0]["trade_id"] == "t00007"


async def test_sweep_scalper_without_match_uses_default_mapping(calls):
    led, _, _ = _scalper_fixture("scalper")
    await sw.run_postmortem_sweep(FakeDB([led]))
    assert calls[0]["entry_reason"] == "long scalper_momentum_1m"
    assert calls[0]["params"]["timeframe"] == "1m"


async def test_null_pool_is_unknown(calls):
    await sw.run_postmortem_sweep(FakeDB([trade(1, pool=None)]))
    assert calls[0]["pool"] == "unknown"


async def test_periodic_run_skipped_while_backfill_runs(calls):
    await sw._SWEEP_LOCK.acquire()
    try:
        r = await sw.run_postmortem_sweep(FakeDB([trade(1)]), wait_for_lock=False)
    finally:
        sw._SWEEP_LOCK.release()
    assert r == {"skipped_busy": True} and calls == []
    r2 = await sw.run_postmortem_sweep(FakeDB([trade(1)]), wait_for_lock=False)
    assert r2["created"] == 1


async def test_scalper_session_calls_postmortem_with_ledger_trade_id(monkeypatch):
    import sys, types
    from src.scalper import session as sess_mod
    got = []

    async def fake_pm(db, t):
        got.append(t)

    async def fake_an(db, t):
        pass
    monkeypatch.setattr(pm, "run_postmortem", fake_pm)
    import src.learning.trade_analyzer as ta
    monkeypatch.setattr(ta, "analyze_trade", fake_an)
    import src.core.db as coredb
    monkeypatch.setattr(coredb, "get_db", lambda: object())

    class Store:
        async def update_trade(self, tid, data): pass
        async def insert_ledger_trade(self, data): return {**data, "id": "ledger-123"}

    now = datetime.now(timezone.utc)
    trade_row = {"id": "x", "symbol": "BTC/USDT", "entry_price": 100.0, "size_units": 1.0,
                 "opened_at": (now - timedelta(minutes=3)).isoformat(), "entry_reason": "senal X"}
    p = {"commission_per_side_pct": 0.001, "cooldown_after_loss_min": 1, "capital_pool": "scalper", "timeframe": "5m"}
    st = {"realized_pnl_usd": 0, "peak_pnl_usd": 0, "wins": 0, "losses": 0, "consecutive_losses": 0}
    await sess_mod._close_trade(Store(), {"id": "s", "strategy": "scalper_momentum_1m"}, trade_row, 101.0, "target", st, p, now)
    assert len(got) == 1
    assert got[0]["trade_id"] == "ledger-123" and got[0]["entry_reason"] == "senal X" and got[0]["pool"] == "scalper"

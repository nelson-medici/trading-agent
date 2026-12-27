"""Reloj de la máquina adelantado: ningún libro ni escáner puede tomar una vela en curso como cerrada."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from src.orchestrator import adaptive_monitor, jobs
from src.research import event_scanner
from src.sandbox import book

T0 = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)      # apertura de la vela en curso (cierra 12:05 real)


def _freeze(monkeypatch, local: datetime, offset_ms):
    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return local
    monkeypatch.setattr(jobs, "datetime", _Clock)
    monkeypatch.setitem(jobs.RUNTIME, "clock_offset_ms", offset_ms)


@pytest.mark.parametrize("offset,expected_ms", [
    (35_000, 35_000), (14_936.0, 14_936), (0, 0), (-9_000, 0), (None, 0), ("x", 0), (True, 0)])
def test_only_discounts_a_clock_that_runs_ahead(monkeypatch, offset, expected_ms):
    _freeze(monkeypatch, T0, offset)
    assert jobs.market_now() == T0 - timedelta(milliseconds=expected_ms)


def test_bar_in_progress_is_not_closed_with_clock_35s_ahead(monkeypatch):
    # Cron local 12:05:30 con 35 s de adelanto = 12:04:55 reales: la vela de 12:00 sigue abierta.
    local = T0 + timedelta(minutes=5, seconds=30)
    df = pd.DataFrame({"ts": pd.to_datetime([T0 - timedelta(minutes=5), T0], utc=True), "close": [1.0, 2.0]})
    assert len(book.closed(df, 5, local)) == 2                # el defecto: la toma como cerrada
    _freeze(monkeypatch, local, 35_000)
    now = jobs.market_now()
    assert list(book.closed(df, 5, now)["close"]) == [1.0]
    assert event_scanner.last_closed_bar(int(now.timestamp() * 1000)) == int((T0 - timedelta(minutes=5)).timestamp() * 1000)


@pytest.mark.parametrize("second", [30, 40, 45])
@pytest.mark.parametrize("offset", [0, 2_300, 14_936, 29_999])
def test_same_bars_as_before_while_offset_is_below_30s(monkeypatch, second, offset):
    # Sin re-baseline: con los desfases vistos hasta hoy (máx. 15,1 s) el conjunto de velas cerradas no cambia.
    local = T0 + timedelta(minutes=5, seconds=second)
    df = pd.DataFrame({"ts": pd.to_datetime([T0 - timedelta(minutes=5), T0, T0 + timedelta(minutes=5)], utc=True)})
    _freeze(monkeypatch, local, offset)
    assert len(book.closed(df, 5, jobs.market_now())) == len(book.closed(df, 5, local)) == 2


def test_skipped_bar_is_recovered_next_cycle(monkeypatch):
    df = pd.DataFrame({"ts": pd.date_range(T0 - timedelta(minutes=10), periods=4, freq="5min")})
    seen = []
    prev = None
    for k in (0, 1):
        _freeze(monkeypatch, T0 + timedelta(minutes=5 * (k + 1), seconds=30), 35_000)
        now = jobs.market_now()
        c = book.closed(df, 5, now)
        seen += [c["ts"].iloc[j] for j in book.candidate_bars(c, 5, prev, now)]
        prev = now
    assert seen == list(pd.to_datetime([T0 - timedelta(minutes=5), T0], utc=True))


def test_jobs_pass_market_now():
    tree = ast.parse(Path(jobs.__file__).read_text(encoding="utf-8"))
    got = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.AsyncFunctionDef) and fn.name in ("run_sandbox_book", "run_sandbox_discretionary", "run_event_scanner",
                                                                 "run_capitulation_bounce"):
            for c in ast.walk(fn):
                if isinstance(c, ast.Call) and any(k.arg == "now" and ast.unparse(k.value) == "market_now()" for k in c.keywords):
                    got.add(fn.name)
    assert got == {"run_sandbox_book", "run_sandbox_discretionary", "run_event_scanner", "run_capitulation_bounce"}


@pytest.mark.asyncio
async def test_attention_does_not_query_missing_table():
    class DB:
        tables = []

        async def select(self, table, *a, **k):
            self.tables.append(table)
            return []
    db = DB()
    res = await adaptive_monitor.evaluate_attention_level(db, "BTC/USDT", "core")
    assert res["mode"] == "idle" and "scalper_radar" not in db.tables


class _Exchange:
    """Como ccxt: timeDifference 0 hasta que la sincronización sale bien."""
    def __init__(self, diff):
        self.options, self.diff = {"timeDifference": 0}, diff

    async def load_time_difference(self):
        if self.diff is None:
            raise ConnectionError("sin red")
        self.options["timeDifference"] = self.diff


@pytest.mark.asyncio
async def test_failed_sync_keeps_last_good_offset(monkeypatch):
    from src.data.market_crypto import CryptoMarketData
    monkeypatch.setitem(jobs.RUNTIME, "clock_offset_ms", None)
    for diff, expected in ((35_000, 35_000), (None, 35_000), (0, 0)):      # medido, corte de red, reloj resincronizado
        md = CryptoMarketData.__new__(CryptoMarketData)
        md.exchange, md._time_synced, md._sync_failures = _Exchange(diff), False, 0
        await md._ensure_time_sync()
        jobs.record_clock_offset(md)
        assert jobs.RUNTIME["clock_offset_ms"] == expected


@pytest.mark.asyncio
async def test_ccxt_offset_sign_is_local_minus_server(monkeypatch):
    import ccxt.async_support as ccxt
    ex = ccxt.binance()
    try:
        async def fetch_time(params={}):
            return ex.milliseconds() - 35_000                # el servidor va 35 s detrás: el reloj local adelanta
        monkeypatch.setattr(ex, "fetch_time", fetch_time)
        await ex.load_time_difference()
        assert 35_000 <= ex.options["timeDifference"] < 36_000
    finally:
        await ex.close()


@pytest.mark.asyncio
async def test_bounce_ignores_hour_in_progress(monkeypatch):
    from src.strategies import capitulation_bounce as cb
    monkeypatch.setattr(cb, "_candles", {})

    class MD:
        async def fetch_ohlcv(self, symbol, tf, limit):
            return [{"ts": (T0 + timedelta(hours=h)).isoformat(), "close": 1.0 + h} for h in (-2, -1, 0)]
    _freeze(monkeypatch, T0 + timedelta(hours=1, seconds=5), 15_000)         # 12:59:50 real: la vela de 12:00 sigue abierta
    closes = await cb._closed_1h(MD(), "SOL/USDT", jobs.market_now())
    assert closes.index[-1] == pd.Timestamp(T0 - timedelta(hours=1))

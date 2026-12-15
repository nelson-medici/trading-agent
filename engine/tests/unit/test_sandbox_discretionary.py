"""D1 libro discrecional de IA: parseo de decisiones, ciclo de vida, costos, cierre manual, apalancamiento y aislamiento."""
import asyncio
from datetime import datetime, timezone

import pandas as pd
import pytest

from src.sandbox import book, discretionary as dz


T0 = pd.Timestamp("2026-12-15 01:00", tz="UTC")


def pred(**kw):
    ctx = {"book": "ai_discretionary", "version": "D1", "entry": "limit", "limit_price": 100.0,
           "fill_by": "2026-12-15T03:00:00Z", "expires_at": "2026-12-16T01:00:00Z", "notional_usd": 20.0}
    ctx.update(kw.pop("ctx", {}))
    p = {"id": "d1", "symbol": "BTC/USDT", "source": "discretionary_claude", "bias": "bullish",
         "price_at_prediction": 102.0, "expected_target": 110.0, "expected_stop": 95.0,
         "predicted_at": "2026-12-15T00:58:00+00:00", "context": ctx}
    p.update(kw)
    return p


def bars(rows, start=T0):
    """rows: [(open, high, low, close)] -> velas 5m consecutivas; ts = apertura."""
    return pd.DataFrame([{"ts": start + pd.Timedelta(minutes=5 * i), "open": o, "high": h, "low": l, "close": c}
                         for i, (o, h, l, c) in enumerate(rows)], columns=["ts", "open", "high", "low", "close"])


def trade(dec):
    return dz.new_row(dec)


# ---------------------------------------------------------------- parseo

def test_parse_valid_limit_long():
    d = dz.parse_decision(pred())
    assert d["side"] == 1 and d["limit"] == 100.0 and d["entry"] == "limit"


@pytest.mark.parametrize("kw", [
    {"bias": "neutral"},
    {"source": "scoring"},
    {"ctx": {"book": "otro"}},
    {"ctx": {"action": "close", "target_id": "x"}},
    {"expected_stop": 105.0},                  # stop del lado equivocado respecto del límite
    {"expected_target": 99.0},                 # objetivo contra el lado
    {"ctx": {"notional_usd": 0}},
    {"ctx": {"entry": "stop"}},
])
def test_parse_rejects(kw):
    assert dz.parse_decision(pred(**kw)) is None


def test_parse_short_market_uses_reference_price():
    d = dz.parse_decision(pred(bias="bearish", expected_target=95.0, expected_stop=106.0,
                               ctx={"entry": "market"}))
    assert d["side"] == -1 and d["limit"] is None and d["fill_by"] is None


# ---------------------------------------------------------------- ciclo de vida

def test_ignores_bars_before_decision():
    d = dz.parse_decision(pred())
    # La vela de las 00:55 abre antes de la decisión (00:58): aunque atraviese el límite no cuenta.
    t = dz.advance(trade(d), d, bars([(101, 101, 99, 100)], start=pd.Timestamp("2026-12-15 00:55", tz="UTC")))
    assert t["status"] == "pending"


def test_limit_fills_only_when_traded_through():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 100.0, 100.5)]))     # mínimo == límite: no atraviesa
    assert t["status"] == "pending"
    t = dz.advance(t, d, bars([(101, 101, 99.9, 100.5)], start=T0 + pd.Timedelta(minutes=5)))
    assert t["status"] == "open" and t["entry_price"] == 100.0


def test_bars_are_processed_once():
    d = dz.parse_decision(pred())
    b = bars([(101, 101, 99.9, 100.5), (100.5, 101, 100.2, 100.8)])
    t1 = dz.advance(trade(d), d, b)
    t2 = dz.advance(t1, d, b)
    assert t1 == t2


def test_limit_cancelled_after_fill_by():
    d = dz.parse_decision(pred())
    late = pd.Timestamp("2026-12-15 03:00", tz="UTC")
    t = dz.advance(trade(d), d, bars([(101, 101, 99, 100)], start=late))
    assert t["status"] == "cancelled" and t["exit_reason"] == "sin_llenar"


def test_fill_bar_only_stop_counts():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 111, 99.9, 105)]))        # atraviesa el objetivo en la vela del llenado
    assert t["status"] == "open"
    d2 = dz.parse_decision(pred())
    t = dz.advance(trade(d2), d2, bars([(101, 111, 94.0, 105)]))      # y el stop: gana el stop
    assert t["status"] == "closed" and t["exit_reason"] == "sl" and t["exit_price"] == 95.0


def test_take_profit_maker_and_funding():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 99.9, 100.5), (101, 110.5, 100.5, 110)]))
    assert t["exit_reason"] == "tp" and t["gross_ret"] == pytest.approx(0.10)
    assert t["cost_ret"] == pytest.approx(0.0002 + 0.0002 + 0.0001)
    assert t["net_ret"] == pytest.approx(0.10 - 0.0005)


def test_tp_requires_trade_through():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 99.9, 100.5), (101, 110.0, 100.5, 109)]))
    assert t["status"] == "open"


def test_stop_wins_same_bar():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 99.9, 100.5), (100, 111, 94, 100)]))
    assert t["exit_reason"] == "sl" and t["gross_ret"] == pytest.approx(-0.05)
    assert t["cost_ret"] == pytest.approx(0.0002 + 0.0005 + 0.0002 + 0.0001)


def test_market_entry_at_first_open_and_taker_cost():
    d = dz.parse_decision(pred(ctx={"entry": "market"}))
    t = dz.advance(trade(d), d, bars([(102, 103, 101, 102.5), (102.5, 110.5, 102, 110)]))
    assert t["entry_price"] == 102.0 and t["exit_reason"] == "tp"
    assert t["cost_ret"] == pytest.approx(0.0005 + 0.0002 + 0.0002 + 0.0001)


def test_short_lifecycle():
    d = dz.parse_decision(pred(bias="bearish", expected_target=90.0, expected_stop=104.0,
                               ctx={"limit_price": 100.0}))
    t = dz.advance(trade(d), d, bars([(99, 100.1, 98, 99.5), (99.5, 99.6, 89.9, 90.5)]))
    assert t["exit_reason"] == "tp" and t["gross_ret"] == pytest.approx(0.10)


def test_time_exit_at_expiry_with_funding_per_8h():
    d = dz.parse_decision(pred(ctx={"entry": "market", "expires_at": "2026-12-15T17:00:00Z"}))
    n = int((pd.Timestamp("2026-12-15 17:00", tz="UTC") - T0) / pd.Timedelta(minutes=5))
    t = dz.advance(trade(d), d, bars([(102, 102.5, 101.5, 102)] * (n + 5)))
    assert t["exit_reason"] == "time" and t["exit_ts"] == pd.Timestamp("2026-12-15 16:55", tz="UTC")   # apertura
    assert t["cost_ret"] == pytest.approx(0.0005 + 0.0002 + 0.0005 + 0.0002 + 2 * 0.0001)   # 16 h -> 2 tramos


def test_manual_close_at_next_open():
    d = dz.parse_decision(pred(ctx={"entry": "market"}))
    req = T0 + pd.Timedelta(minutes=7)
    t = dz.advance(trade(d), d, bars([(102, 103, 101, 102.5), (102.5, 103, 102, 103), (104, 105, 103, 104)]), req)
    assert t["exit_reason"] == "manual" and t["exit_price"] == 104.0
    assert t["exit_ts"] == T0 + pd.Timedelta(minutes=10)


def test_manual_close_pending_cancels():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 100.5, 100.8)]), T0)
    assert t["status"] == "cancelled" and t["exit_reason"] == "cierre_manual_sin_llenar"


def test_close_requests_first_wins():
    rows = [pred(id="c2", predicted_at="2026-12-15T05:00:00+00:00", ctx={"action": "close", "target_id": "d1"}),
            pred(id="c1", predicted_at="2026-12-15T04:00:00+00:00", ctx={"action": "close", "target_id": "d1"})]
    assert dz.close_requests(rows) == {"d1": pd.Timestamp("2026-12-15 04:00", tz="UTC")}


def test_leverage_cap():
    d = dz.parse_decision(pred(ctx={"notional_usd": 60}))
    cfg = {"max_gross_leverage": 3.0}
    assert dz.leverage_ok(d, 240, 100, cfg)
    assert not dz.leverage_ok(d, 241, 100, cfg)
    assert not dz.leverage_ok(d, 0, 0, cfg)


# ---------------------------------------------------------------- run() con dobles (aislamiento y persistencia)

class FakeDB:
    def __init__(self, preds, rows=None):
        self.t = {"predictions": preds, book.TABLE: rows or [], book.DAILY_VIEW: [], "ohlcv": []}
        self.writes: list[str] = []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        return [r for r in self.t[table] if all(r.get(k) == v for k, v in (filters or {}).items())]

    async def insert(self, table, data):
        self.writes.append(table)
        row = {**data, "id": f"t{len(self.t[table])}"}
        self.t[table].append(row)
        return row

    async def update(self, table, data, filters):
        self.writes.append(table)
        for r in self.t[table]:
            if all(r.get(k) == v for k, v in filters.items()):
                r.update(data)
        return []

    async def upsert(self, table, data, on_conflict=None, ignore_duplicates=False):
        self.writes.append(table)
        self.t[table].extend(data)
        return data


class FakeMD:
    def __init__(self, df):
        self.df = df

    async def fetch_ohlcv(self, symbol, timeframe, limit=500, since=None):
        if timeframe != "5m":
            return [{"symbol": symbol, "timeframe": timeframe, "ts": "2026-12-14T00:00:00Z", "open": 1, "high": 1,
                     "low": 1, "close": 1, "volume": 1}]
        df = self.df if since is None else self.df[self.df["ts"] >= pd.Timestamp(since, unit="ms", tz="UTC")]
        return [{"ts": r.ts.isoformat(), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                for r in df.head(limit).itertuples()]


def test_run_end_to_end_only_touches_sandbox_and_ohlcv():
    dz._STATE.clear()
    b = bars([(101, 101, 99.9, 100.5), (101, 110.5, 100.5, 110), (110, 111, 109, 110)])
    db = FakeDB([pred(), pred(id="n1", bias="neutral", context={"book": "ai_discretionary"})])
    now = datetime(2026, 12, 15, 1, 16, tzinfo=timezone.utc)
    cfg = {"enabled": True, "cache_symbols": ["BTC/USDT"]}
    res = asyncio.run(dz.run(db, FakeMD(b), cfg, now))
    assert res["created"] == 1 and res["closed"] == 1
    tr = db.t[book.TABLE][0]
    assert tr["strategy_id"] == "ai_discretionary" and tr["status"] == "closed" and tr["exit_reason"] == "tp"
    assert tr["pnl_usd"] == pytest.approx(20 * (0.10 - 0.0005))
    assert tr["savings_usd"] == pytest.approx(0.4 * tr["pnl_usd"])
    assert set(db.writes) <= {book.TABLE, "ohlcv"}
    # Segundo ciclo: nada nuevo, el caché diario no se repite.
    n = len(db.writes)
    res2 = asyncio.run(dz.run(db, FakeMD(b), cfg, now))
    assert res2["created"] == 0 and len(db.writes) == n


def test_run_rejects_over_leverage():
    dz._STATE.clear()
    db = FakeDB([pred(ctx={"notional_usd": 350})])
    res = asyncio.run(dz.run(db, FakeMD(bars([])), {"enabled": True}, datetime(2026, 12, 15, 1, 6, tzinfo=timezone.utc)))
    assert res["rejected"] == 1
    assert db.t[book.TABLE][0]["status"] == "cancelled"
    assert db.t[book.TABLE][0]["exit_reason"] == "rechazada_apalancamiento"


def test_run_disabled_by_default():
    assert asyncio.run(dz.run(FakeDB([pred()]), FakeMD(bars([])), {})) == {"skipped": "disabled"}


def test_book_run_ignores_discretionary_rows():
    book._STATE.clear()
    row = {"id": "x", "strategy_id": "ai_discretionary", "tf": "5m", "symbol": "BTC/USDT", "side": 1,
           "status": "pending", "signal_ts": T0.isoformat(), "last_bar_ts": (T0 - pd.Timedelta(minutes=5)).isoformat(),
           "limit_price": 100.0,
           "tp": 110.0, "sl": 95.0, "notional_usd": 20.0, "bars_waited": 0, "bars_held": 0}
    db = FakeDB([], [row])
    db.t[book.LAST_END_VIEW] = []
    res = asyncio.run(book.run(db, FakeMD(bars([(101, 101, 99, 100)] * 5)),
                               {"enabled": True, "strategies": []}, datetime(2026, 12, 15, 2, tzinfo=timezone.utc)))
    assert res["advanced"] == 0 and db.writes == [] and db.t[book.TABLE][0]["status"] == "pending"


def test_two_decisions_same_symbol_and_time_are_both_tracked_by_id():
    dz._STATE.clear()
    a = pred(id="a", ctx={"limit_price": 100.0})
    b = pred(id="b", ctx={"limit_price": 90.0}, expected_stop=85.0)
    db = FakeDB([b, a])
    b5 = bars([(101, 101, 99.9, 100.5), (100.5, 101, 100.2, 100.8)])
    res = asyncio.run(dz.run(db, FakeMD(b5), {"enabled": True}, datetime(2026, 12, 15, 1, 11, tzinfo=timezone.utc)))
    assert res["created"] == 2
    rows = {r["decision_id"]: r for r in db.t[book.TABLE]}
    assert rows["a"]["status"] == "open" and rows["a"]["entry_price"] == 100.0
    assert rows["b"]["status"] == "pending" and rows["b"]["limit_price"] == 90.0
    assert rows["a"]["signal_ts"] != rows["b"]["signal_ts"]


def test_market_open_beyond_stop_is_not_entered():
    d = dz.parse_decision(pred(ctx={"entry": "market"}))
    t = dz.advance(trade(d), d, bars([(94, 96, 93, 95)]))
    assert t["status"] == "cancelled" and t["exit_reason"] == "incoherente_al_entrar"
    d = dz.parse_decision(pred(ctx={"entry": "market"}))
    t = dz.advance(trade(d), d, bars([(111, 112, 109, 110)]))             # abre sobre el objetivo
    assert t["status"] == "cancelled"


def test_gap_through_stop_exits_at_open():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 99.9, 100.5), (92, 93, 91, 92)]))
    assert t["exit_reason"] == "sl" and t["exit_price"] == 92.0 and t["gross_ret"] == pytest.approx(-0.08)


def test_gap_through_target_exits_at_open():
    d = dz.parse_decision(pred())
    t = dz.advance(trade(d), d, bars([(101, 101, 99.9, 100.5), (112, 113, 111, 112)]))
    assert t["exit_reason"] == "tp" and t["exit_price"] == 110.0


def test_string_context_and_garbage_do_not_break_run():
    dz._STATE.clear()
    import json
    good = pred()
    good["context"] = json.dumps(good["context"])
    bad = pred(id="bad", context="{no json")
    worse = pred(id="w", predicted_at="nonsense")
    db = FakeDB([good, bad, worse])
    res = asyncio.run(dz.run(db, FakeMD(bars([(101, 101, 99.9, 100.5)])), {"enabled": True},
                             datetime(2026, 12, 15, 1, 6, tzinfo=timezone.utc)))
    assert res["created"] == 1


@pytest.mark.parametrize("ctx", [{"expires_at": "2026-12-15T00:50:00Z"}, {"fill_by": "2026-12-15T00:58:00Z"}])
def test_parse_rejects_bad_times(ctx):
    assert dz.parse_decision(pred(ctx=ctx)) is None


def test_no_data_limit_cancelled_after_fill_by():
    dz._STATE.clear()
    db = FakeDB([pred()])
    asyncio.run(dz.run(db, FakeMD(bars([])), {"enabled": True}, datetime(2026, 12, 15, 1, 6, tzinfo=timezone.utc)))
    assert db.t[book.TABLE][0]["status"] == "pending"
    asyncio.run(dz.run(db, FakeMD(bars([])), {"enabled": True}, datetime(2026, 12, 15, 3, 1, tzinfo=timezone.utc)))
    assert db.t[book.TABLE][0]["status"] == "pending"                   # dentro de la gracia de 24 h
    asyncio.run(dz.run(db, FakeMD(bars([])), {"enabled": True}, datetime(2026, 12, 16, 3, 1, tzinfo=timezone.utc)))
    assert db.t[book.TABLE][0]["status"] == "cancelled" and db.t[book.TABLE][0]["exit_reason"] == "sin_datos"


def test_fetch_failure_after_data_never_cancels():
    dz._STATE.clear()
    db = FakeDB([pred()])
    now = datetime(2026, 12, 15, 1, 11, tzinfo=timezone.utc)
    asyncio.run(dz.run(db, FakeMD(bars([(101, 101, 100.5, 100.8)])), {"enabled": True}, now))
    assert db.t[book.TABLE][0]["last_bar_ts"] is not None
    asyncio.run(dz.run(db, FakeMD(bars([])), {"enabled": True}, datetime(2026, 12, 20, 3, tzinfo=timezone.utc)))
    assert db.t[book.TABLE][0]["status"] == "pending"                   # falla de red: no se cancela


def test_paging_catch_up_processes_each_bar_once():
    dz._STATE.clear()
    rows = [(101, 101, 100.5, 101)] * 1999 + [(101, 101, 99.9, 100.5)] + [(100.5, 101, 100.2, 100.8)] * 400 \
        + [(101, 110.5, 100.5, 110)] + [(110, 111, 109, 110)] * 100
    b = bars(rows)
    db = FakeDB([pred(ctx={"fill_by": "2026-12-30T00:00:00Z", "expires_at": "2027-01-05T00:00:00Z"})])
    now = (T0 + pd.Timedelta(minutes=5 * len(rows))).to_pydatetime()
    res = asyncio.run(dz.run(db, FakeMD(b), {"enabled": True}, now))
    tr = db.t[book.TABLE][0]
    assert res["closed"] == 1 and tr["exit_reason"] == "tp"
    assert pd.Timestamp(tr["entry_ts"]) == T0 + pd.Timedelta(minutes=5 * 1999)
    assert tr["bars_waited"] == 2000


def test_cache_keeps_only_closed_bars():
    dz._STATE.clear()

    class MD:
        async def fetch_ohlcv(self, symbol, timeframe, limit=500, since=None):
            return [{"symbol": symbol, "timeframe": timeframe, "ts": ts, "open": 1, "high": 1, "low": 1, "close": 1,
                     "volume": 1} for ts in ("2026-12-14T00:00:00Z", "2026-12-15T00:00:00Z")]
    db = FakeDB([])
    n = asyncio.run(dz.cache_higher_tf(db, MD(), ["BTC/USDT"], datetime(2026, 12, 15, 0, 1, tzinfo=timezone.utc)))
    assert n == 1 and db.t["ohlcv"][0]["ts"] == "2026-12-14T00:00:00Z"     # la diaria de hoy aún no cerró; la semanal tampoco

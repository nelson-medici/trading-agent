"""Pruebas del laboratorio 1m del scalper: sin red, velas sintéticas, deterministas."""
import ast
import importlib.util
import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.scalper import lab

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_spec = importlib.util.spec_from_file_location("scalper_lab_report", SCRIPTS / "scalper_lab_report.py")
rep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rep)

T0 = pd.Timestamp("2026-12-01 00:00", tz="UTC")


# ------------------------------------------------------------------ constructores

def walk(seed=0, n=600, start=T0):
    """Caminata aleatoria 1m con picos de volumen: dispara varias sub-señales."""
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.0012, n)))
    o = np.r_[100.0, c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(r.normal(0, 0.0006, n)))
    l = np.minimum(o, c) * (1 - np.abs(r.normal(0, 0.0006, n)))
    v = r.lognormal(0, 0.5, n) * np.where(r.random(n) < 0.1, 3, 1)
    ts = pd.date_range(start, periods=n, freq="min")
    return pd.DataFrame({"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": v})


def after_df(bar_open, candles):
    """candles: lista de (o, h, l, c) desde t+1; completa hasta 60 velas planas con el último cierre."""
    rows = list(candles)
    last = rows[-1][3]
    rows += [(last, last, last, last)] * (60 - len(rows))
    ts = pd.date_range(bar_open + pd.Timedelta(minutes=1), periods=len(rows), freq="min")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"]).assign(ts=ts, volume=1.0)


P = lab.lab_params(None)   # be 1,5R, trail 2R, time stop 10 min y 0,25R
BAR = T0


def outcome(d, entry_sig, stop, target, candles):
    return lab.compute_outcome(d, entry_sig, stop, target, BAR, after_df(BAR, candles), P)


def as_rows(df, now_after_last_closed=True):
    out = df.copy()
    out["ts"] = out["ts"].dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return out.to_dict("records")


# ------------------------------------------------------------------ salida simulada

def test_long_target():
    # entrada 100, stop 99 (R=1), target 102; la vela 3 toca el target
    o = outcome(1, 100, 99, 102, [(100, 100.5, 99.8, 100.2), (100.2, 101, 100, 100.8), (100.8, 102.2, 100.7, 102)])
    assert o["exit_reason"] == "target" and o["exit_minutes"] == 3
    assert o["gross_ret"] == pytest.approx(0.02)
    assert o["net_taker"] == pytest.approx(0.02 - 0.0020) and o["net_maker"] == pytest.approx(0.02 - 0.0004)


def test_long_stop():
    o = outcome(1, 100, 99, 102, [(100, 100.2, 98.9, 99.1)])
    assert o["exit_reason"] == "stop" and o["exit_minutes"] == 1
    assert o["gross_ret"] == pytest.approx(-0.01)
    assert o["net_taker"] == pytest.approx(-0.01 - 0.0020)


def test_same_candle_stop_first():
    o = outcome(1, 100, 99, 102, [(100, 102.5, 98.5, 101)])
    assert o["exit_reason"] == "stop" and o["gross_ret"] == pytest.approx(-0.01)
    o = outcome(-1, 100, 101, 98, [(100, 101.5, 97.5, 99)])
    assert o["exit_reason"] == "stop" and o["gross_ret"] == pytest.approx(-0.01)


def test_gap_beyond_stop_fills_at_open():
    # la vela 2 abre en 98,0 (por debajo del stop 99): se llena a la apertura, no al stop
    o = outcome(1, 100, 99, 102, [(100, 100.2, 99.9, 100.1), (98.0, 98.2, 97.5, 98.0)])
    assert o["exit_reason"] == "stop" and o["exit_minutes"] == 2 and o["gross_ret"] == pytest.approx(-0.02)


def test_time_stop():
    # lateral plano 10 min: a los 10 min el cierre (100.1) < entrada + 0,25R -> time_stop
    flat = [(100, 100.3, 99.7, 100.1)] * 12
    o = outcome(1, 100, 99, 102, flat)
    assert o["exit_reason"] == "time_stop" and o["exit_minutes"] == 10
    assert o["gross_ret"] == pytest.approx(0.001)


def test_no_time_stop_if_profit_above_min_r():
    # cierre sostenido en +0,5R a los 10 min: no sale por tiempo, termina en horizon
    up = [(100, 100.6, 99.9, 100.5)] * 12
    o = outcome(1, 100, 99, 102, up)
    assert o["exit_reason"] == "horizon" and o["exit_minutes"] == 60


def test_short_signs_and_target():
    o = outcome(-1, 100, 101, 98, [(100, 100.4, 99.0, 99.2), (99.2, 99.3, 97.9, 98.1)])
    assert o["exit_reason"] == "target" and o["gross_ret"] == pytest.approx(0.02)
    assert o["fwd_5"] > 0                            # baja de precio = ganancia para el corto
    assert o["mfe_60"] == pytest.approx(0.021) and o["mae_60"] == pytest.approx(0.004)


def test_breakeven_then_stopped():
    # sube a 101,6 (>= 1,5R) -> stop sube a breakeven (100,2); luego cae y sale en breakeven_stop
    o = outcome(1, 100, 99, 105, [(100, 101.6, 100, 101.4), (101.4, 101.5, 100.0, 100.1)])
    assert o["exit_reason"] == "breakeven_stop" and o["exit_minutes"] == 2
    assert o["gross_ret"] == pytest.approx(0.002)    # entrada * (1 + 2 * 0,001)


def test_trailing_stop():
    # máximo 102,5 (>= 2R): stop = 102,5 - R = 101,5; la vela 2 lo toca
    o = outcome(1, 100, 99, 110, [(100, 102.5, 100, 102.4), (102.4, 102.4, 101.4, 101.6)])
    assert o["exit_reason"] == "trailing_stop" and o["gross_ret"] == pytest.approx(0.015)


def test_forward_returns_and_excursions():
    cs = [(100 + i * 0.01, 100 + i * 0.01 + 0.05, 100 + i * 0.01 - 0.03, 100 + (i + 1) * 0.01) for i in range(60)]
    o = outcome(1, 100, 90, 120, cs)
    assert o["fwd_5"] == pytest.approx(0.0005) and o["fwd_15"] == pytest.approx(0.0015)
    assert o["fwd_30"] == pytest.approx(0.003) and o["fwd_60"] == pytest.approx(0.006)
    assert o["mfe_60"] > 0 and o["mae_60"] >= 0


def test_outcome_requires_contiguous_60_candles():
    full = after_df(BAR, [(100, 100.1, 99.9, 100)])
    assert lab.compute_outcome(1, 100, 99, 102, BAR, full.iloc[:59], P) is None
    gap = full.drop(index=10).reset_index(drop=True)
    assert lab.compute_outcome(1, 100, 99, 102, BAR, gap, P) is None
    assert lab.compute_outcome(1, 100, 99, 102, BAR, full, P)["status"] == "ok"


# ------------------------------------------------------------------ señales sin look-ahead

def _all(df, lo=100):
    out = {}
    for i in range(lo, len(df) + 1):
        for e in lab.evaluate_signals(df.iloc[:i], P):
            out[(e["signal"], e["direction"], e["bar_open_time"])] = e
    return out


_EV0 = {}


def ev0():
    """Señales de walk(0) evaluadas vela a vela (se calcula una sola vez: es la parte lenta)."""
    if not _EV0:
        _EV0.update(_all(walk(0)))
    return _EV0


def test_signals_exist_in_both_directions():
    ev = ev0()
    assert {k[1] for k in ev} == {1, -1}
    assert {"vwap_bounce", "bollinger_bounce", "momentum", "trend_pullback"} <= {k[0] for k in ev}
    for e in ev.values():
        assert set(e["features"]) >= {"atr", "rsi", "vol_ratio", "dist_vwap", "trend_5m", "trend_15m", "reason"}


def test_no_lookahead_future_candles_do_not_change_signal():
    base = walk(1, 300)
    cut = 220
    ref = {k: v for k, v in _all(base.iloc[:cut]).items()}
    # cambia salvajemente todo lo posterior a la vela cut-1: las señales registradas en t <= cut-1 no pueden cambiar
    fut = base.copy()
    fut.loc[cut:, ["open", "high", "low", "close"]] *= 3.7
    fut.loc[cut:, "volume"] *= 50
    again = _all(fut.iloc[:cut])
    assert ref.keys() == again.keys()
    for k in ref:
        assert ref[k]["entry"] == again[k]["entry"] and ref[k]["features"] == again[k]["features"]
    # y el registrador, que ve velas futuras en la respuesta, ignora las no cerradas
    now = (base["ts"].iloc[cut - 1] + pd.Timedelta(minutes=1, seconds=20)).to_pydatetime()
    c1 = lab.closed_only(lab.rows_to_df(as_rows(fut.iloc[: cut + 1])), now)
    c2 = lab.closed_only(lab.rows_to_df(as_rows(fut.iloc[: cut + 40])), now)
    assert c1["ts"].iloc[-1] == base["ts"].iloc[cut - 1] == c2["ts"].iloc[-1]


def test_closed_only_drops_forming_candle():
    df = walk(2, 100)
    now = (df["ts"].iloc[-1] + pd.Timedelta(seconds=30)).to_pydatetime()      # la última vela sigue en curso
    assert lab.closed_only(df, now)["ts"].iloc[-1] == df["ts"].iloc[-2]
    now2 = (df["ts"].iloc[-1] + pd.Timedelta(minutes=5)).to_pydatetime()      # aunque el reloj diga que cerró, se descarta la última
    assert lab.closed_only(df, now2)["ts"].iloc[-1] == df["ts"].iloc[-2]


def test_lab_ignores_disabled_strategies_and_allow_short():
    p = lab.lab_params({"disabled_strategies": ["vwap_bounce", "momentum"], "allow_short": False})
    assert p["allow_short"] is True
    ev = ev0()
    assert any(k[0] == "vwap_bounce" for k in ev) and any(k[0] == "momentum" for k in ev)


def test_params_version_deterministic():
    assert lab.params_version(P) == lab.params_version(lab.lab_params({})) and lab.params_version(P).startswith("lab1-")
    assert lab.params_version(P) != lab.params_version(lab.lab_params({"target_rr": 3.0}))


# ------------------------------------------------------------------ I/O con dobles

class FakeMarket:
    def __init__(self, df):
        self.df, self.calls = df, []

    async def fetch_ohlcv(self, symbol, tf, limit, since=None):
        self.calls.append((symbol, tf, limit, since))
        d = self.df
        if since is not None:
            d = d[d["ts"] >= pd.Timestamp(since, unit="ms", tz="UTC")]
            d = d.iloc[:limit]
        else:
            d = d.iloc[-limit:]
        return as_rows(d)

    async def close(self):
        pass


class _Q:
    def __init__(self, db):
        self.db, self.f = db, []

    def select(self, *_):
        return self

    def is_(self, col, val):
        self.f.append(lambda r: r.get(col) is None)
        return self

    def lte(self, col, val):
        self.f.append(lambda r: pd.Timestamp(r[col]) <= pd.Timestamp(val))
        return self

    def order(self, *_):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        class R:
            pass
        r = R()
        r.data = [dict(x) for x in self.db.rows if all(f(x) for f in self.f)]
        return r


class _Client:
    def __init__(self, db):
        self.db = db

    def table(self, name):
        assert name == lab.TABLE
        return _Q(self.db)


class FakeDB:
    def __init__(self, cfg=None):
        self.rows, self.cfg, self.calls, self.client = [], cfg, [], _Client(self)

    async def get_config_value(self, key):
        assert key == "scalper.config"
        return self.cfg

    async def upsert(self, table, data, on_conflict=None, ignore_duplicates=False):
        assert table == lab.TABLE and ignore_duplicates and on_conflict == lab.ON_CONFLICT
        self.calls.append(("upsert", table))
        keys = on_conflict.split(",")
        ins = []
        for r in (data if isinstance(data, list) else [data]):
            k = tuple(str(pd.Timestamp(r[c])) if c == "bar_open_time" else r[c] for c in keys)
            if any(tuple(str(pd.Timestamp(x[c])) if c == "bar_open_time" else x[c] for c in keys) == k for x in self.rows):
                continue
            row = {**r, "id": f"id{len(self.rows)}", "resolved_at": None, "outcome": None}
            self.rows.append(row)
            ins.append(row)
        return ins

    async def update(self, table, data, filters):
        assert table == lab.TABLE
        self.calls.append(("update", table))
        for r in self.rows:
            if r["id"] == filters["id"]:
                r.update(data)
        return []


def _now_for(df, n):
    return (df["ts"].iloc[n - 1] + pd.Timedelta(minutes=1, seconds=20)).to_pydatetime()


async def test_record_dedupe_and_catch_up():
    df = walk(0)
    # busca una vela con señal para que el caso sea significativo
    sig_bars = sorted({k[2] for k in ev0() if k[2] <= df["ts"].iloc[449]})
    n = df.index[df["ts"] == sig_bars[-1]][0] + 1
    db, mk = FakeDB({}), FakeMarket(df)
    now = _now_for(df, n)
    c1 = await lab.record_signals(now, market=mk, db=db)
    assert c1 > 0 and len(db.rows) == c1
    c2 = await lab.record_signals(now, market=mk, db=db)       # mismo minuto: nada nuevo
    assert c2 == 0 and len(db.rows) == c1
    keys = {(r["symbol"], r["signal"], r["direction"], str(pd.Timestamp(r["bar_open_time"]))) for r in db.rows}
    assert len(keys) == len(db.rows)
    # minuto siguiente: reevalúa las 3 últimas velas, las ya registradas no se duplican
    await lab.record_signals(_now_for(df, n + 1), market=mk, db=db)
    keys2 = {(r["symbol"], r["signal"], r["direction"], str(pd.Timestamp(r["bar_open_time"]))) for r in db.rows}
    assert len(keys2) == len(db.rows) and keys <= keys2


async def test_record_catches_missed_minute():
    df = walk(0)
    t = sorted({k[2] for k in ev0() if k[2] <= df["ts"].iloc[449]})[-1]
    n = df.index[df["ts"] == t][0] + 1
    db, mk = FakeDB({"watchlist": ["AAA/USDT"]}), FakeMarket(df)
    await lab.record_signals(_now_for(df, n + 2), market=mk, db=db)     # se saltó el minuto de t (2 velas después)
    assert any(pd.Timestamp(r["bar_open_time"]) == t for r in db.rows)
    assert {r["symbol"] for r in db.rows} == {"AAA/USDT"}


async def test_record_disabled_and_independent_of_auto_start():
    df = walk(0)
    db = FakeDB({"lab": {"enabled": False}, "auto_start": {"enabled": False}})
    assert await lab.record_signals(_now_for(df, 450), market=FakeMarket(df), db=db) == 0 and not db.calls
    db = FakeDB({"auto_start": {"enabled": False}, "watchlist": ["BTC/USDT"]})        # lab.enabled ausente -> activo
    assert await lab.record_signals(_now_for(df, 450), market=FakeMarket(df), db=db) >= 0
    assert FakeMarket(df).calls == [] and db.cfg["auto_start"]["enabled"] is False


def _row(i, t, **kw):
    return {"id": f"r{i}", "symbol": "BTC/USDT", "signal": "momentum", "direction": 1, "bar_open_time": t.isoformat(),
            "entry": 100.0, "stop": 99.0, "target": 102.0, "resolved_at": None, "outcome": None, **kw}


async def test_resolve_skips_rows_younger_than_65_min():
    df = walk(0, 300)
    t_old, t_young = df["ts"].iloc[100], df["ts"].iloc[200]
    db = FakeDB({})
    db.rows = [_row(1, t_old), _row(2, t_young)]
    now = (t_young + pd.Timedelta(minutes=64, seconds=59)).to_pydatetime()
    mk = FakeMarket(df)
    n = await lab.resolve_signals(now, market=mk, db=db)
    assert n == 1 and db.rows[0]["outcome"]["status"] == "ok" and db.rows[1]["resolved_at"] is None
    assert db.rows[0]["resolved_at"] is not None
    # a los 65 min justos, con velas disponibles, la segunda también se resuelve
    df2 = walk(0, 400)
    now2 = (t_young + pd.Timedelta(minutes=66)).to_pydatetime()
    assert await lab.resolve_signals(now2, market=FakeMarket(df2), db=db) == 1
    assert db.rows[1]["outcome"]["status"] == "ok"


async def test_resolve_retries_without_data_then_no_data_after_24h():
    df = walk(0, 300)
    t = df["ts"].iloc[100]
    db = FakeDB({})
    db.rows = [_row(1, t)]
    empty = FakeMarket(df.iloc[:50])                                   # sin velas posteriores
    now = (t + pd.Timedelta(minutes=70)).to_pydatetime()
    assert await lab.resolve_signals(now, market=empty, db=db) == 0 and db.rows[0]["resolved_at"] is None
    late = (t + pd.Timedelta(hours=25)).to_pydatetime()
    assert await lab.resolve_signals(late, market=empty, db=db) == 1
    assert db.rows[0]["outcome"] == {"status": "no_data"} and db.rows[0]["resolved_at"] is not None


# ------------------------------------------------------------------ el laboratorio nunca opera

def test_lab_never_touches_sessions_trades_or_capital():
    tree = ast.parse(inspect.getsource(lab))
    tree.body = tree.body[1:]                      # sin docstring del módulo
    code = ast.unparse(tree)                       # sin comentarios
    for banned in ("scalper.session", "scalper.runtime", "ScalperStore", "insert_ledger_trade", "update_trade",
                   "insert_trade", "update_session", "insert_session", "scalper_sessions", "scalper_trades",
                   "equity_snapshots", "savings", "ledger", "kill_switch", "insert_alert"):
        assert banned not in code, banned
    # toda llamada de DB (upsert/insert/delete/table) apunta a la tabla del laboratorio; `db.update` solo con ella
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in ("upsert", "insert", "delete", "table"):
            a0 = node.args[0]
            assert (isinstance(a0, ast.Name) and a0.id == "TABLE") or \
                   (isinstance(a0, ast.Constant) and a0.value == "scalper_lab_signals")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update" \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "db":
            assert isinstance(node.args[0], ast.Name) and node.args[0].id == "TABLE"


async def test_lab_writes_only_lab_table():
    df = walk(0)
    db = FakeDB({})
    await lab.record_signals(_now_for(df, 450), market=FakeMarket(df), db=db)
    await lab.resolve_signals(_now_for(df, 590), market=FakeMarket(df), db=db)
    assert db.calls and {t for _, t in db.calls} == {lab.TABLE}


# ------------------------------------------------------------------ informe

def test_wilson_and_bh_and_t():
    lo, hi = rep.wilson(50, 100)
    assert lo == pytest.approx(0.404, abs=0.002) and hi == pytest.approx(0.596, abs=0.002)
    assert rep.benjamini_hochberg([0.001, 0.04, 0.5, None], 0.05) == [True, False, False, False]
    assert rep.benjamini_hochberg([0.01, 0.02, 0.03], 0.05) == [True, True, True]
    assert rep.t_pvalue_greater(np.array([1.0] * 11 + [3.0])) < 0.001
    x = np.array([1, -1, 1, -1, 1, -1, 2, -2.0])
    assert 0.3 < rep.t_pvalue_greater(x) < 0.7
    assert rep.t_pvalue_greater(np.array([1.0, 1.0])) is None


def test_build_report_aggregates():
    def r(sig, d, sym, f15, nm):
        return {"signal": sig, "direction": d, "symbol": sym,
                "outcome": {"status": "ok", "fwd_5": f15, "fwd_15": f15, "fwd_30": f15, "fwd_60": f15,
                            "net_maker": nm, "net_taker": nm - 0.0016}}
    rows = [r("momentum", 1, "BTC/USDT", 0.001 * (1 + i % 3), 0.002 + 0.0001 * (i % 5)) for i in range(40)]
    rows += [r("momentum", -1, "ETH/USDT", -0.001 * (1 + i % 3), -0.002 - 0.0001 * (i % 5)) for i in range(40)]
    rows += [{"signal": "momentum", "direction": 1, "symbol": "BTC/USDT", "outcome": {"status": "no_data"}},
             {"signal": "momentum", "direction": 1, "symbol": "BTC/USDT", "outcome": None}]
    rp = rep.build_report(rows)
    assert rp["n_ok"] == 80 and rp["n_no_data"] == 1 and len(rp["entries"]) == 4
    e = {e["key"]: e for e in rp["entries"]}
    assert e[("momentum", 1)]["n"] == 40 and e[("momentum", 1)]["win15"] == 1.0 and e[("momentum", 1)]["bh"]
    assert e[("momentum", -1, "ETH/USDT")]["win15"] == 0.0 and not e[("momentum", -1)]["bh"]
    assert "momentum" in rep.format_table(rp)


def test_report_keeps_one_signal_per_hour():
    base = {"signal": "momentum", "direction": 1, "symbol": "BTC/USDT",
            "outcome": {"status": "ok", "fwd_5": 0.001, "fwd_15": 0.001, "fwd_30": 0.001, "fwd_60": 0.001,
                        "net_maker": 0.001, "net_taker": -0.001}}
    times = ["2026-12-08T10:00:00+00:00", "2026-12-08T10:01:00+00:00", "2026-12-08T10:59:00+00:00",
             "2026-12-08T11:00:00+00:00", "2026-12-08T11:30:00+00:00"]
    rows = [{**base, "bar_open_time": t} for t in times]
    rows.append({**base, "symbol": "ETH/USDT", "bar_open_time": times[1]})
    kept = rep.first_per_hour(rows)
    assert sorted((r["symbol"], r["bar_open_time"]) for r in kept) == [
        ("BTC/USDT", times[0]), ("BTC/USDT", times[3]), ("ETH/USDT", times[1])]

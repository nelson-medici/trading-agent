"""E13-S sombra prospectiva: equivalencia con el backtest, estado parcial, causalidad, start_ts/cooldown, run() con
fakes en memoria (sin red ni DB) y stop sobre media armónica."""
import importlib.util
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.research import e13_shadow as sh

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("e13_bt_for_shadow", SCRIPTS / "backtest_e13_ladder.py")
bt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt)

T0 = pd.Timestamp("2026-01-01", tz="UTC")


@pytest.fixture(autouse=True)
def _reset():
    sh._STATE.clear()
    yield
    sh._STATE.clear()


def make_df(seed, n=1700, crashes=((900, 0.05), (1250, 0.07)), vol=0.001):
    """Caminata con crashes inyectados (caída total `d` repartida en 6 velas) y rebote parcial lento."""
    rng = np.random.default_rng(seed)
    r = rng.normal(0, vol, n)
    for i, d in crashes:
        r[i:i + 6] -= d / 6
        r[i + 6:i + 60] += (d * 0.3) / 54
    c = 100 * np.exp(np.cumsum(r))
    o = np.concatenate([[100.0], c[:-1]])
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.0005, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.0005, n)))
    idx = pd.date_range(T0, periods=n, freq="h", tz="UTC")
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": 1.0}, index=idx)


SEEDS = [1, 2, 3, 4, 5, 6]
SERIES = [make_df(s, crashes=((900 + 7 * s, 0.04 + 0.01 * s), (1250 + 11 * s, 0.05 + 0.012 * s))) for s in SEEDS]


def test_equivalence_with_script_on_closed_events():
    total = 0
    for df in SERIES:
        ref, _ = bt.find_events(df, asset="X")
        got = {e["i1"]: e for e in sh.detect(df, df.index[0] - pd.Timedelta(days=1))}
        for r in ref:
            g = got[r["i1"]]
            assert g["status"] == "closed"
            assert [t["entry_price"] for t in g["tranches"]] == r["ladder"]["entries"]
            assert g["ladder"]["entry_idx"] == r["ladder"]["entry_idx"]
            assert g["exit_price"] == r["ladder"]["exit_px"] and g["exit_reason"] == r["ladder"]["reason"]
            assert g["mae"] == r["ladder"]["mae"]
            assert g["ret_deployed_net"] == bt.ladder_ret_deployed(r["ladder"]["entries"], r["ladder"]["exit_px"], bt.FEE)
            assert g["ret_alloc_net"] == bt.ladder_ret(r["ladder"]["entries"], r["ladder"]["exit_px"], bt.FEE)
            assert g["single_entry_price"] == r["single"]["entry"] and g["single_exit_price"] == r["single"]["exit_px"]
            assert g["single_exit_reason"] == r["single"]["reason"]
            assert g["single_ret_net"] == bt.single_ret(r["single"]["entry"], r["single"]["exit_px"], bt.FEE)
            assert g["t1_cross_ts"] == r["ts"] and g["t1_z"] == r["z"]
            total += 1
        # sin eventos fantasma de cierre: todo evento cerrado de detect y completo en el script está en el script
        assert {r["i1"] for r in ref} <= set(got)
    assert total >= 6


def arrays(n, o=100.0, l=100.0, c=100.0):
    return np.full(n, o), np.full(n, l), np.full(n, c)


def test_ladder_progress_truncated_does_not_count_future_entry():
    i1 = 10
    for n, expect in ((i1 + 1, []), (i1 + 2, [i1 + 1]), (i1 + 3, [i1 + 1, i1 + 2]), (i1 + 4, [i1 + 1, i1 + 2, i1 + 3])):
        z = np.zeros(n)
        z[i1] = -3.2
        if i1 + 1 < n:
            z[i1 + 1] = -4.6
        if i1 + 2 < n:
            z[i1 + 2] = -6.1
        o = 100.0 - np.arange(n)
        l, c = o.copy(), o.copy()
        res = sh.ladder_progress(o, l, c, z, i1)
        assert res["status"] == "open" and res["exit_px"] is None
        assert res["entry_idx"] == expect
        assert res["entries"] == [float(o[j]) for j in expect]


def test_ladder_progress_matches_simulate_ladder_when_complete():
    for df in SERIES:
        z = bt.z24(df["close"])
        o, l, c = df["open"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
        for i1 in np.nonzero(z <= -3)[0][:40]:
            a, b = bt.simulate_ladder(o, l, c, z, int(i1)), sh.ladder_progress(o, l, c, z, int(i1))
            if a is None:
                assert b["status"] == "open"
            else:
                assert b["status"] == "closed" and all(b[k] == a[k] for k in a)


def test_single_progress_open_and_closed():
    o, l, c = arrays(200)
    assert sh.single_progress(o, l, c, 199)["status"] == "open" and sh.single_progress(o, l, c, 199)["entry"] is None
    s = sh.single_progress(o, l, c, 150)
    assert s["status"] == "open" and s["entry"] == 100.0
    assert bt.simulate_single(o, l, c, 100) == {k: v for k, v in sh.single_progress(o, l, c, 100).items()
                                                if k in ("entry", "exit_px", "reason", "mae")}
    l2 = l.copy()
    l2[105] = 80.0
    s = sh.single_progress(o, l2, c, 100)
    assert s["status"] == "closed" and s["reason"] == "stop" and s["exit_px"] == pytest.approx(82.0)


def test_causality_future_bars_do_not_change_past():
    checked_open = 0
    for df in SERIES[:4]:
        full = {e["t1_cross_ts"]: e for e in sh.detect(df, df.index[0])}
        for cut in range(900, len(df), 17):
            part = sh.detect(df.iloc[:cut], df.index[0])
            for e in part:
                f = full[e["t1_cross_ts"]]
                if e["status"] == "closed":
                    assert all(e[k] == f[k] for k in ("tranches", "exit_price", "exit_reason", "ret_deployed_net",
                                                        "single_ret_net", "mae", "exit_ts"))
                else:
                    checked_open += 1
                    assert f["tranches"][:len(e["tranches"])] == e["tranches"]
    assert checked_open > 0


def _start_df(second_offset):
    return make_df(7, crashes=((900, 0.08), (900 + second_offset, 0.08)))


def test_start_ts_excludes_but_still_blocks_cooldown():
    df = _start_df(110)  # el segundo crash cae dentro del cooldown del primero
    full = sh.detect(df, df.index[0])
    assert len(full) >= 1 and len({e["i1"] for e in full if 1000 <= e["i1"] < 1100}) == 0
    first = full[0]
    after = sh.detect(df, first["t1_cross_ts"])        # T1 == start: excluido
    assert all(e["t1_cross_ts"] > first["t1_cross_ts"] for e in after)
    assert [e["i1"] for e in after] == [e["i1"] for e in full[1:]]
    assert not any(first["i1"] < e["i1"] < first["ladder"]["event_end"] + sh.COOLDOWN for e in after)
    # control: sin bloqueo (crash lejos del cooldown) se detecta
    df2 = _start_df(400)
    ev2 = sh.detect(df2, df2.index[0])
    assert any(e["i1"] >= 1300 for e in ev2)
    # start posterior al primer T1: el segundo sigue visible solo si no estaba en cooldown
    only_second = sh.detect(df2, ev2[0]["t1_cross_ts"])
    assert [e["i1"] for e in only_second] == [e["i1"] for e in ev2[1:]]


# ------------------------------------------------------------------ run() con fakes

class FakeDB:
    def __init__(self):
        self.tables = {sh.TABLE: [], "config": [], "alerts": []}

    async def select(self, table, columns=None, filters=None, **kw):
        return [dict(r) for r in self.tables[table] if all(r.get(k) == v for k, v in (filters or {}).items())]

    async def insert(self, table, data):
        data = dict(data)
        if table == sh.TABLE:
            data["id"] = str(len(self.tables[table]) + 1)
        self.tables[table].append(data)
        return data

    async def update(self, table, data, filters):
        for r in self.tables[table]:
            if r["id"] == filters["id"]:
                r.update(data)
        return []


class FakeMD:
    """Devuelve las últimas `limit` velas de la serie visibles en `now` (incluye la vela en formación, como Binance)."""

    def __init__(self, df):
        self.df = df
        self.now = None

    async def fetch_ohlcv(self, sym, tf, limit=1000):
        assert tf == "1h" and limit == 1000
        d = self.df if self.now is None else self.df[self.df.index <= self.now]
        return [{"ts": ts.isoformat(), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                for ts, r in d.iloc[-limit:].iterrows()]


CFG = {"enabled": True, "symbols": ["BTC/USDT"], "alloc_usd": 30}


async def go(db, md, k, df=None, cfg=CFG):
    now = at(df if df is not None else md.df, k)
    md.now = pd.Timestamp(now)
    return await sh.run(db, md, cfg, now=now)


def at(df, k):
    """`now` justo después del cierre de la vela k."""
    return (df.index[k] + pd.Timedelta(hours=1, minutes=4)).to_pydatetime()


@pytest.mark.asyncio
async def test_run_disabled_writes_nothing():
    db = FakeDB()
    res = await go(db, FakeMD(SERIES[0]), 1000, cfg={"enabled": False})
    assert res == {"skipped": "disabled"} and all(not v for v in db.tables.values())


@pytest.mark.asyncio
async def test_run_lifecycle_insert_update_close_and_immutable():
    df = make_df(11, crashes=((900, 0.07),))
    md = FakeMD(df)
    db = FakeDB()
    r0 = await go(db, md, 880)                    # primera corrida: fija el start, sin eventos
    assert r0["inserted"] == 0 and len(db.tables["config"]) == 1
    start = pd.Timestamp(db.tables["config"][0]["value"]["start"])
    assert start == df.index[880] + pd.Timedelta(hours=1)
    ev = sh.detect(df, start)
    END = ev[0]["i1"] + 150                                         # el evento ya cerró y sigue en la ventana
    assert len(ev) == 1
    i1 = ev[0]["i1"]
    r1 = await go(db, md, i1 + 2)                  # evento abierto
    assert r1["inserted"] == 1 and db.tables[sh.TABLE][0]["status"] == "open"
    assert pd.Timestamp(db.tables[sh.TABLE][0]["shadow_start_ts"]) == start
    assert [a["title"] for a in db.tables["alerts"]] == ["[E13] evento abierto BTC/USDT"]
    assert all(a["category"] == "research" and a["metadata"]["symbol"] == "BTC/USDT" for a in db.tables["alerts"])
    await go(db, md, i1 + 5)
    r2 = await go(db, md, i1 + 10)
    assert r2["updated"] == 1 and len(db.tables[sh.TABLE]) == 1 and len(db.tables["alerts"]) == 1
    sh._STATE.clear()                                                   # reinicio del motor: el start sale de la DB
    r3 = await go(db, md, END)                                       # cierre
    row = db.tables[sh.TABLE][0]
    assert r3["closed"] == 1 and row["status"] == "closed" and row["exit_reason"] == "tiempo"
    assert [a["title"] for a in db.tables["alerts"]][-1] == "[E13] evento cerrado BTC/USDT"
    assert "vs entrada única" in db.tables["alerts"][-1]["message"] and len(db.tables["alerts"]) == 2
    expected_pnl = row["ret_deployed_net"] * 10 * len(row["tranches"])
    assert row["pnl_usd"] == pytest.approx(expected_pnl) and row["virtual_alloc_usd"] == 30
    snap = dict(row)
    # cambian los datos de la vela de salida: la fila cerrada no se toca, se avisa el mismatch
    df2 = df.copy()
    exit_bar = pd.Timestamp(row["exit_ts"]) - pd.Timedelta(hours=1)
    df2.loc[exit_bar, "close"] *= 1.05
    r4 = await go(db, FakeMD(df2), END)
    assert r4["mismatch"] == 1 and r4["updated"] == 0 and db.tables[sh.TABLE][0] == snap
    assert len(db.tables["alerts"]) == 2


@pytest.mark.asyncio
async def test_start_from_table_minimum_when_present():
    df = make_df(11, crashes=((900, 0.07),))
    db = FakeDB()
    old = pd.Timestamp("2026-01-20", tz="UTC")
    db.tables[sh.TABLE].append({"id": "x", "symbol": "ETH/USDT", "t1_cross_ts": "2026-02-01T00:00:00+00:00",
                                "shadow_start_ts": old.isoformat(), "status": "closed"})
    await go(db, FakeMD(df), 880)
    assert sh._STATE["start"] == old and db.tables["config"] == []


# ------------------------------------------------------------------ stop sobre media armónica

def test_stop_uses_harmonic_mean_not_arithmetic():
    i1, n = 5, 40
    o = np.full(n, 100.0)
    o[i1 + 2:] = 90.0
    c, l = o.copy(), o.copy()
    z = np.zeros(n)
    z[i1], z[i1 + 1] = -3.2, -4.6
    harm = 2 / (1 / 100 + 1 / 90)
    arith = 95.0
    l[i1 + 4] = harm * 0.82 + 0.1            # entre stop armónico y aritmético: NO debe saltar
    assert harm * 0.82 < l[i1 + 4] <= arith * 0.82
    res = sh.ladder_progress(o, l, c, z, i1)
    assert res["reason"] != "stop" or res["exit_idx"] != i1 + 4
    l[i1 + 6] = harm * 0.82 - 0.1
    res = sh.ladder_progress(o, l, c, z, i1)
    assert res["status"] == "closed" and res["reason"] == "stop" and res["exit_idx"] == i1 + 6
    assert res["exit_px"] == pytest.approx(harm * 0.82)
    assert res["entries"] == [100.0, 90.0]

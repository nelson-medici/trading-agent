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
            if all(r.get(k) == v for k, v in filters.items()):
                r.update(data)
        return []


class FakeMD:
    """Devuelve las últimas `limit` velas de la serie visibles en `now` (incluye la vela en formación, como Binance)."""

    def __init__(self, df):
        self.df = df
        self.now = None

    async def fetch_ohlcv(self, sym, tf, limit=1000, since=None):
        assert tf == "1h" and limit <= sh.LIMIT
        d = self.df if self.now is None else self.df[self.df.index <= self.now]
        if since is not None:   # como Binance: `limit` velas desde `since`
            d = d[d.index >= pd.Timestamp(since, unit="ms", tz="UTC")].iloc[:limit]
        else:
            d = d.iloc[-limit:]
        return [{"ts": ts.isoformat(), "open": o, "high": h, "low": l, "close": c}
                for ts, o, h, l, c in zip(d.index, d["open"], d["high"], d["low"], d["close"])]


def _cfg(db, key):
    return [r for r in db.tables["config"] if r["key"] == key]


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
    assert r0["inserted"] == 0 and len(_cfg(db, sh.START_KEY)) == 1
    start = pd.Timestamp(_cfg(db, sh.START_KEY)[0]["value"]["start"])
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
    assert sh._STATE["start"] == old and _cfg(db, sh.START_KEY) == []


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


# ------------------------------------------------------------------ ventana deslizante, caída, cooldown, pin

def _ref_t1s(df, start):
    ref, _ = bt.find_events(df, asset="X")
    return {r["ts"] for r in ref if r["ts"] > start}


def _no_overlap(rows):
    rows = sorted(rows, key=lambda r: pd.Timestamp(r["t1_cross_ts"]))
    for a, b in zip(rows, rows[1:]):
        assert pd.Timestamp(b["t1_cross_ts"]) - pd.Timedelta(hours=1) >= \
            pd.Timestamp(a["event_end_ts"]) + pd.Timedelta(hours=sh.COOLDOWN)


async def _drive(df, k0, k1, step=1):
    md, db = FakeMD(df), FakeDB()
    for k in range(k0, k1 + 1, step):
        await go(db, md, k)
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("seed,drop", [(11, 0.07), (3, 0.12), (11, 0.12), (3, 0.07)])
@pytest.mark.parametrize("relapse", [None, 100])
async def test_sliding_window_matches_script_events(monkeypatch, seed, drop, relapse):
    """Ventana de 1000 velas (zona z24 de ~280): el T1 sale de la zona antes del fin del cooldown; sin eventos fantasma."""
    monkeypatch.setattr(sh, "LIMIT", 500)
    crashes = ((900, drop),) if relapse is None else ((900, drop), (900 + relapse, drop))
    df = make_df(seed, n=1700, crashes=crashes)
    k0 = 880
    start = df.index[k0] + pd.Timedelta(hours=1)
    expected = _ref_t1s(df, start)
    assert expected, "la serie debe producir al menos un evento"
    first = min(expected)
    k1 = int((first - T0) / pd.Timedelta(hours=1)) + 400
    db = await _drive(df, k0, min(k1, len(df) - 2))
    rows = db.tables[sh.TABLE]
    assert {pd.Timestamp(r["t1_cross_ts"]) for r in rows} == {t for t in expected if t <= df.index[min(k1, len(df) - 2)]}
    assert all(r["status"] == "closed" for r in rows if pd.Timestamp(r["t1_cross_ts"]) < first + pd.Timedelta(hours=250))
    _no_overlap(rows)


@pytest.mark.asyncio
async def test_sliding_window_full_size_long_series():
    df = make_df(11, n=3700, crashes=((1500, 0.07),))
    start = df.index[1480] + pd.Timedelta(hours=1)
    expected = _ref_t1s(df, start)
    db = await _drive(df, 1480, 3000, step=5)
    assert {pd.Timestamp(r["t1_cross_ts"]) for r in db.tables[sh.TABLE]} == {t for t in expected if t < df.index[3000]}
    assert len(db.tables[sh.TABLE]) >= 1
    _no_overlap(db.tables[sh.TABLE])


def _old_open_row(df, k=100):
    t1 = df.index[k] + pd.Timedelta(hours=1)
    return {"id": "old", "symbol": "BTC/USDT", "t1_cross_ts": t1.isoformat(), "status": "open",
            "shadow_start_ts": (t1 - pd.Timedelta(hours=5)).isoformat(),
            "event_end_ts": (df.index[k + 2] + sh.HOLD * pd.Timedelta(hours=1)).isoformat(), "stale_alerted_at": None,
            "exit_price": None}


@pytest.mark.asyncio
async def test_long_outage_open_row_untouched_single_stale_alert_and_gap_info():
    df = make_df(5, n=1700, crashes=())
    db = FakeDB()
    row = _old_open_row(df)
    db.tables[sh.TABLE].append(dict(row))
    prev = (df.index[300] + pd.Timedelta(hours=1)).isoformat()   # última vela observada antes de la caída
    db.tables["config"].append({"key": sh.LASTBAR_KEY, "value": {"BTC/USDT": prev}})
    md = FakeMD(df)
    for k in (1650, 1651, 1652):
        await go(db, md, k)
    stored = db.tables[sh.TABLE][0]
    assert {k: v for k, v in stored.items() if k != "stale_alerted_at"} == {k: v for k, v in row.items() if k != "stale_alerted_at"}
    assert stored["stale_alerted_at"] is not None and len(db.tables[sh.TABLE]) == 1
    stale = [a for a in db.tables["alerts"] if a["title"] == "[E13] evento abierto sin datos para cerrarlo"]
    assert len(stale) == 1 and stale[0]["level"] == "warning" and stale[0]["category"] == "research"
    gap = [a for a in db.tables["alerts"] if a["title"].startswith("[E13] hueco de velas")]
    assert len(gap) == 1 and gap[0]["level"] == "info" and gap[0]["metadata"]["from"] == pd.Timestamp(prev).isoformat()
    assert len(db.tables["alerts"]) == 2


def test_detect_blocked_until_and_known():
    df = make_df(11, crashes=((900, 0.07),))
    ev = sh.detect(df, df.index[0])
    assert len(ev) == 1
    e = ev[0]
    far = e["event_end_ts"] + (sh.COOLDOWN + 500) * pd.Timedelta(hours=1)
    assert sh.detect(df, df.index[0], blocked_until=far) == []
    assert [x["i1"] for x in sh.detect(df, df.index[0], blocked_until=far, known={e["t1_cross_ts"]})] == [e["i1"]]
    # equivalencia exacta con event_end = last_cross + HOLD
    assert e["event_end_ts"] == df.index[e["ladder"]["last_cross"]] + sh.HOLD * pd.Timedelta(hours=1)
    just = df.index[e["i1"]]  # bloqueo que termina justo en la apertura del cruce: no bloquea
    assert len(sh.detect(df, df.index[0], blocked_until=just)) == 1
    assert sh.detect(df, df.index[0], blocked_until=df.index[-1] + pd.Timedelta(hours=1)) == []


@pytest.mark.asyncio
async def test_no_new_row_with_t1_inside_cooldown_of_stored_row():
    df = make_df(11, crashes=((900, 0.07),))
    e = sh.detect(df, df.index[0])[0]
    db = FakeDB()
    t1r = e["t1_cross_ts"] - pd.Timedelta(hours=30)       # fila guardada previa cuyo cooldown cubre el T1 del evento
    db.tables[sh.TABLE].append({"id": "p", "symbol": "BTC/USDT", "t1_cross_ts": t1r.isoformat(), "status": "closed",
                                "shadow_start_ts": df.index[0].isoformat(), "exit_price": 1.0, "ret_deployed_net": 0.0,
                                "event_end_ts": (e["event_end_ts"] - pd.Timedelta(hours=40)).isoformat()})
    md = FakeMD(df)
    await go(db, md, e["i1"] + 5)
    await go(db, md, e["i1"] + 200)
    assert len(db.tables[sh.TABLE]) == 1
    # y el helper directo, también en sentido inverso
    row = db.tables[sh.TABLE][0]
    assert sh._conflicts(e, [row])
    far = dict(row, t1_cross_ts=(e["t1_cross_ts"] + pd.Timedelta(hours=2000)).isoformat(),
               event_end_ts=(e["t1_cross_ts"] + pd.Timedelta(hours=2072)).isoformat())
    assert not sh._conflicts(e, [far])


@pytest.mark.asyncio
async def test_rules_pin_blocks_writes(monkeypatch):
    assert sh.rules_mismatches() == []
    df = make_df(11, crashes=((900, 0.07),))
    for name, val in (("HOLD", 48), ("COOLDOWN", 24), ("STOP", 0.2), ("FEE", 0.001), ("THRESHOLDS", (-2.5, -4.5, -6.0))):
        with monkeypatch.context() as m:
            m.setattr(sh.e13, name, val)
            db = FakeDB()
            res = await go(db, FakeMD(df), 1000)
            assert res == {"skipped": "rules_mismatch"} and all(not v for v in db.tables.values()), name
    with monkeypatch.context() as m:   # ventana de sigma distinta
        orig = sh.e13.z24

        def z600(close):
            lc = np.log(close)
            return (lc.diff(24) / (lc.diff().rolling(600).std() * np.sqrt(24))).to_numpy()
        m.setattr(sh.e13, "z24", z600)
        db = FakeDB()
        assert await go(db, FakeMD(df), 1000) == {"skipped": "rules_mismatch"} and all(not v for v in db.tables.values())
    assert sh.e13.z24 is orig and sh.rules_mismatches() == []


def test_migration_029_contract():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "029_e13_shadow_events.sql").read_text()
    from src.core.migrations import _FORBIDDEN
    assert not _FORBIDDEN.search(sql)
    for frag in ("event_end_ts", "single_exit_ts", "stale_alerted_at", "before update", "OLD.status = 'closed'",
                 "create or replace function", "drop trigger if exists"):
        assert frag in sql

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
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "STATE_FILE", tmp_path / "state" / "e13_shadow_state.json")  # nunca el engine/data real
    sh._STATE.clear()
    sh._MISMATCH_LOGGED.clear()
    yield
    sh._STATE.clear()
    sh._MISMATCH_LOGGED.clear()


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
        anchor = sh.find_anchor(bt.z24(df["close"]))
        assert anchor >= sh.PIN_SIGMA_WINDOW + sh.QUIET        # z válido desde 720 + racha de 144 velas quietas
        elig = [r for r in ref if r["i1"] >= anchor]            # lo anterior al ancla no se emite
        assert set(got) == {r["i1"] for r in elig}
        for r in elig:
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
        assert {r["i1"] for r in elig} <= set(got)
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
    return make_df(7, crashes=((1100, 0.08), (1100 + second_offset, 0.08)))


def test_start_ts_excludes_but_still_blocks_cooldown():
    df = _start_df(110)  # el segundo crash cae dentro del cooldown del primero
    full = sh.detect(df, df.index[0])
    assert len(full) >= 1 and len({e["i1"] for e in full if 1200 <= e["i1"] < 1300}) == 0
    first = full[0]
    after = sh.detect(df, first["t1_cross_ts"])        # T1 == start: excluido
    assert all(e["t1_cross_ts"] > first["t1_cross_ts"] for e in after)
    assert [e["i1"] for e in after] == [e["i1"] for e in full[1:]]
    assert not any(first["i1"] < e["i1"] < first["ladder"]["event_end"] + sh.COOLDOWN for e in after)
    # control: sin bloqueo (crash lejos del cooldown) se detecta
    df2 = _start_df(400)
    ev2 = sh.detect(df2, df2.index[0])
    assert any(e["i1"] >= 1500 for e in ev2)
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
    df = make_df(11, crashes=((1100, 0.07),))
    md = FakeMD(df)
    db = FakeDB()
    r0 = await go(db, md, 1080)                    # primera corrida: fija el start, sin eventos
    assert r0["inserted"] == 0 and len(_cfg(db, sh.START_KEY)) == 1
    start = pd.Timestamp(_cfg(db, sh.START_KEY)[0]["value"]["start"])
    assert start == df.index[1080] + pd.Timedelta(hours=1)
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
    """Ventana de 1200 velas (zona z24 de 480, usable 192 por MAX_REACH): el T1 sale de la zona antes del fin del cooldown;
    sin eventos fantasma. (Con LIMIT=500 -> 1000 velas la zona z24 es 280 < 288: nunca hay evento elegible.)"""
    monkeypatch.setattr(sh, "LIMIT", 600)
    crashes = ((1100, drop),) if relapse is None else ((1100, drop), (1100 + relapse, drop))
    df = make_df(seed, n=2100, crashes=crashes)
    k0 = 1080
    start = df.index[k0] + pd.Timedelta(hours=1)
    expected = _ref_t1s(df, start)
    assert expected, "la serie debe producir al menos un evento"
    first = min(expected)
    k1 = int((first - T0) / pd.Timedelta(hours=1)) + 500  # T1 sale de la zona z24 (480 velas) antes del final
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
    sh._save_lastbar({"BTC/USDT": prev})
    md = FakeMD(df)
    for k in (1650, 1651, 1652):
        await go(db, md, k)
    stored = db.tables[sh.TABLE][0]
    assert {k: v for k, v in stored.items() if k != "stale_alerted_at"} == {k: v for k, v in row.items() if k != "stale_alerted_at"}
    assert stored["stale_alerted_at"] is not None and len(db.tables[sh.TABLE]) == 1
    stale = [a for a in db.tables["alerts"] if a["title"] == "[E13] evento abierto sin datos para cerrarlo"]
    assert len(stale) == 1 and stale[0]["level"] == "warn" and stale[0]["category"] == "research"
    gap = [a for a in db.tables["alerts"] if a["title"].startswith("[E13] hueco de velas")]
    assert len(gap) == 1 and gap[0]["level"] == "warn" and gap[0]["metadata"]["from"] == pd.Timestamp(prev).isoformat()
    assert len(db.tables["alerts"]) == 2
    assert "se pierden" in gap[0]["message"] and gap[0]["metadata"]["to"] == df.index[720 + sh.QUIET].isoformat()
    assert not _cfg(db, "e13_shadow_lastbar")   # nada de lastbar en config


def test_detect_blocked_until_and_known():
    df = make_df(11, crashes=((1100, 0.07),))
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
    df = make_df(11, crashes=((1100, 0.07),))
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


# ------------------------------------------------------------------ B1: sin eventos fantasma tras caída

class FailSinceMD(FakeMD):
    """El 2.º pedido (con `since`) devuelve [] mientras fail=True."""
    fail = False

    async def fetch_ohlcv(self, sym, tf, limit=1000, since=None):
        if since is not None and self.fail:
            return []
        return await super().fetch_ohlcv(sym, tf, limit=limit, since=since)


def _crash_series():
    df = make_df(11, n=2800, crashes=((1500, 0.12),))
    ref, _ = bt.find_events(df, asset="X")
    assert len(ref) == 1
    return df, ref[0]


def _assert_matches_script(row, r):
    lad, sg = r["ladder"], r["single"]
    assert pd.Timestamp(row["t1_cross_ts"]) == r["ts"] and row["status"] == "closed"
    assert [t["entry_price"] for t in row["tranches"]] == lad["entries"]
    assert row["exit_price"] == lad["exit_px"] and row["exit_reason"] == lad["reason"]
    assert row["ret_deployed_net"] == bt.ladder_ret_deployed(lad["entries"], lad["exit_px"], bt.FEE)
    assert row["ret_alloc_net"] == bt.ladder_ret(lad["entries"], lad["exit_px"], bt.FEE)
    assert row["single_ret_net"] == bt.single_ret(sg["entry"], sg["exit_px"], bt.FEE)
    assert row["mae"] == lad["mae"]


@pytest.mark.asyncio
async def test_scenario_a_engine_down_tail_inside_zone_no_ghost():
    df, r = _crash_series()
    i1 = r["i1"]
    k = i1 + 1279 + 5            # ventana 2000: z24 válido desde el índice k-1279 = i1+5: el T1 ya no, la cola sí
    z = bt.z24(df["close"])
    assert (z[i1 + 5:i1 + 20] <= -3).any() and np.isnan(sh.e13.z24(df["close"].iloc[k - 1999:k + 1])[i1 - (k - 1999)])
    md, db = FakeMD(df), FakeDB()
    for kk in (i1 - 20, i1 - 19):                 # el motor corre antes del evento y cae
        await go(db, md, kk)
    await go(db, md, k)                            # vuelve con la ventana 2000 ya deslizada
    assert db.tables[sh.TABLE] == []
    gap = [a for a in db.tables["alerts"] if a["title"].startswith("[E13] hueco de velas")]
    assert len(gap) == 1 and gap[0]["level"] == "warn" and "se pierden" in gap[0]["message"]
    assert gap[0]["metadata"]["from"] == _ts_of(df, i1 - 19)
    await go(db, md, k + 1)
    await go(db, md, k + 2)
    assert db.tables[sh.TABLE] == []
    assert len([a for a in db.tables["alerts"] if a["title"].startswith("[E13] hueco de velas")]) == 1   # una sola vez


def _ts_of(df, k):
    return (df.index[k] + pd.Timedelta(hours=1)).isoformat()


def _anchor_ts(df, k, n):
    """Apertura de la vela ancla de la ventana de n velas que termina en la vela k (incluida)."""
    w = df.iloc[k - n + 1:k + 1]
    return w.index[sh.find_anchor(bt.z24(w["close"]))]


def _gaps(db):
    return [a for a in db.tables["alerts"] if a["title"].startswith("[E13] hueco")]


@pytest.mark.asyncio
async def test_scenario_b_15_day_outage_short_window_then_real_event():
    df, r = _crash_series()
    i1 = r["i1"]
    md, db = FailSinceMD(df), FakeDB()
    await go(db, md, i1 - 23)                      # start; luego caída de ~15 días (360 velas) que cubre el evento
    kb = i1 - 23 + 360
    md.fail = True
    res = await go(db, md, kb)                     # 2.º pedido vacío: 1000 velas; el T1 queda fuera de la zona z válido
    assert db.tables[sh.TABLE] == [] and res["inserted"] == 0
    anc = _anchor_ts(df, kb, 999)
    assert anc > df.index[i1]                      # el evento real cae antes del ancla: no se registra con la ventana corta
    gap = _gaps(db)
    assert len(gap) == 1 and gap[0]["metadata"] == {"experiment": "e13-shadow", "symbol": "BTC/USDT",
                                                    "from": _ts_of(df, i1 - 23), "to": anc.isoformat()}
    assert sh._load_lastbar() == {"BTC/USDT": _ts_of(df, kb)}
    md.fail = False
    await go(db, md, kb + 1)                       # ventana completa: la cadena desde su ancla ve el T1 real
    assert len(db.tables[sh.TABLE]) == 1
    _assert_matches_script(db.tables[sh.TABLE][0], r)
    assert len(_gaps(db)) == 1                     # una sola vez
    await go(db, md, kb + 2)
    assert len(db.tables[sh.TABLE]) == 1 and len(_gaps(db)) == 1


@pytest.mark.asyncio
async def test_short_window_with_gap_alerts_once_exact_range():
    df, r = _crash_series()
    md, db = FailSinceMD(df), FakeDB()
    await go(db, md, 1100)
    md.fail = True
    k = 2700
    await go(db, md, k)
    await go(db, md, k + 1)
    await go(db, md, k + 2)
    md.fail = False
    await go(db, md, k + 3)
    gap = _gaps(db)
    assert len(gap) == 1 and gap[0]["level"] == "warn" and gap[0]["metadata"]["from"] == _ts_of(df, 1100)
    assert gap[0]["metadata"]["to"] == _anchor_ts(df, k, 999).isoformat()
    assert "se pierden" in gap[0]["message"] and gap[0]["metadata"]["from"] in gap[0]["message"]
    assert db.tables[sh.TABLE] == []


def test_no_anchor_no_new_events():
    df = make_df(11, crashes=((1100, 0.07),))
    ev = sh.detect(df, df.index[0])[0]
    assert ev["i1"] > 0
    # sin ancla: z válido solo en la racha (cortando la ventana a 720 + 143 velas) -> nada nuevo
    short = df.iloc[:sh.PIN_SIGMA_WINDOW + sh.QUIET - 1]
    assert sh.find_anchor(bt.z24(short["close"])) is None and sh.detect(short, df.index[0]) == []
    assert sh.find_anchor(bt.z24(df.iloc[:sh.PIN_SIGMA_WINDOW + sh.QUIET]["close"])) == sh.PIN_SIGMA_WINDOW + sh.QUIET


def _z_quiet(n, quiet_from, quiet_len, nan_head=0):
    z = np.full(n, -3.5)
    z[:nan_head] = np.nan
    z[quiet_from:quiet_from + quiet_len] = -1.0
    return z


def test_anchor_143_vs_144_quiet_bars():
    assert sh.QUIET == 144
    for length, want in ((143, None), (144, 100 + 144), (200, 100 + 144)):
        assert sh.find_anchor(_z_quiet(400, 100, length)) == want
    z = _z_quiet(400, 100, 144)
    z[150] = -3.0                       # z == umbral cruza: corta la racha
    assert sh.find_anchor(z) is None
    z = _z_quiet(400, 100, 144)
    z[150] = np.nan                     # z inválido corta la racha
    assert sh.find_anchor(z) is None
    z = _z_quiet(500, 100, 143)         # racha corta, luego otra completa: la PRIMERA ancla
    z[243] = -9.0
    z[244:388] = 0.0
    assert sh.find_anchor(z) == 388
    assert sh.find_anchor(np.full(300, np.nan)) is None and sh.find_anchor(np.zeros(144)) == 144


def test_anchor_exactness_143_would_suffice_144_is_margin():
    """allowed = ultimo_cruce + HOLD + COOLDOWN con ultimo_cruce <= s-1: a lo sumo s+143; la ancla es a = s+144."""
    s = 1000
    last_cross = s - 1
    allowed = last_cross + sh.HOLD + sh.COOLDOWN
    assert allowed == s + 143 and s + sh.QUIET > allowed - 1   # la vela a ya está libre (incluso a-1)


def test_detect_does_not_emit_new_events_before_anchor_but_recomputes_known():
    # crash a 100 velas del primer instante válido: T1 < ancla (720 + 144)
    df = make_df(3, n=1400, crashes=((760, 0.10),))
    ref, _ = bt.find_events(df, asset="X")
    assert ref and ref[0]["i1"] < sh.PIN_SIGMA_WINDOW + sh.QUIET
    assert sh.detect(df, df.index[0]) == []
    got = sh.detect(df, df.index[0], known={ref[0]["ts"]})
    assert [e["i1"] for e in got] == [ref[0]["i1"]] and got[0]["status"] == "closed"
    assert got[0]["ret_deployed_net"] == bt.ladder_ret_deployed(ref[0]["ladder"]["entries"], ref[0]["ladder"]["exit_px"], bt.FEE)


# ------------------------------------------------------------------ archivo de estado, L6, pin, trigger

def test_state_file_missing_corrupt_and_atomic(tmp_path):
    assert sh._load_lastbar() == {}                              # ausente
    sh._save_lastbar({"BTC/USDT": "2026-01-01T00:00:00+00:00"})   # crea el directorio
    assert sh.STATE_FILE.parent == tmp_path / "state" and sh._load_lastbar() == {"BTC/USDT": "2026-01-01T00:00:00+00:00"}
    assert [p.name for p in sh.STATE_FILE.parent.iterdir()] == ["e13_shadow_state.json"]   # sin tmp residual
    for junk in ("{no json", "[1, 2]", ""):
        sh.STATE_FILE.write_text(junk)
        assert sh._load_lastbar() == {}


@pytest.mark.asyncio
async def test_run_with_corrupt_state_no_gap_alert_and_writes_state(tmp_path):
    df = make_df(5, n=1700, crashes=())
    sh.STATE_FILE.parent.mkdir(parents=True)
    sh.STATE_FILE.write_text("garbage")
    db = FakeDB()
    await go(db, FakeMD(df), 1650)
    assert db.tables["alerts"] == [] and not _cfg(db, "e13_shadow_lastbar")
    assert sh._load_lastbar() == {"BTC/USDT": _ts_of(df, 1650)}
    assert sh.STATE_FILE.is_relative_to(tmp_path)
    real = Path(__file__).resolve().parents[2] / "data" / "e13_shadow_state.json"
    assert sh.STATE_FILE != real
    ignored = (Path(__file__).resolve().parents[3] / ".gitignore").read_text()
    assert "engine/data/" in ignored


def test_default_state_file_is_in_ignored_engine_data():
    import importlib
    mod = importlib.reload(sh)
    assert mod.STATE_FILE == Path(mod.__file__).resolve().parents[2] / "data" / "e13_shadow_state.json"


@pytest.mark.asyncio
async def test_mismatch_logged_once_per_row(monkeypatch):
    df = make_df(11, crashes=((1100, 0.07),))
    md, db = FakeMD(df), FakeDB()
    await go(db, md, 1080)
    ev = sh.detect(df, df.index[1080])[0]
    await go(db, md, ev["i1"] + 150)
    row = db.tables[sh.TABLE][0]
    df2 = df.copy()
    df2.loc[pd.Timestamp(row["exit_ts"]) - pd.Timedelta(hours=1), "close"] *= 1.05
    calls = []
    monkeypatch.setattr(sh.log, "warning", lambda *a, **k: calls.append(a[0]))
    for _ in range(3):
        r = await go(db, FakeMD(df2), ev["i1"] + 150)
        assert r["mismatch"] == 1
    assert calls.count("e13_shadow_mismatch") == 1


def test_pin_function_reference_values():
    assert sh.e13._wavg([100.0, 50.0]) == pytest.approx(200 / 3)
    assert sh.e13.ladder_ret_deployed([100.0, 50.0], 110.0, 0.002) == pytest.approx(0.648)
    assert sh.e13.ladder_ret([100.0, 50.0], 110.0, 0.002) == pytest.approx(0.432)
    assert sh.e13.single_ret(100.0, 110.0, 0.002) == pytest.approx(0.098)
    assert sh.rules_mismatches() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name,fn", [
    ("_wavg", lambda p: sum(p) / len(p)),
    ("ladder_ret_deployed", lambda e, x, f: 0.0),
    ("ladder_ret", lambda e, x, f: 0.0),
    ("single_ret", lambda e, x, f: x / e - 1),            # sin costo
])
async def test_pin_function_behavior_blocks_writes(monkeypatch, name, fn):
    monkeypatch.setattr(sh.e13, name, fn)
    assert any(name.lstrip("_") in m.lstrip("_") for m in sh.rules_mismatches())
    db = FakeDB()
    assert await go(db, FakeMD(make_df(11, crashes=((1100, 0.07),))), 1200) == {"skipped": "rules_mismatch"}
    assert all(not v for v in db.tables.values())


def test_migration_029_delete_trigger_and_comments():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "029_e13_shadow_events.sql").read_text()
    assert "before update or delete on public.e13_shadow_events" in sql
    assert "TG_OP = 'DELETE'" in sql and "return OLD" in sql and "raise exception" in sql
    assert sql.count("drop trigger if exists e13_shadow_events_immutable") == 1
    assert "CIERRES de vela" in sql and "APERTURAS de vela" in sql


def test_quiet_derived_from_pinned_constants():
    assert sh.QUIET == sh.PIN_HOLD + sh.PIN_COOLDOWN == 144 and not hasattr(sh, "MAX_REACH")


# ------------------------------------------------------------------ barrido: filas de run() ⊆ find_events(historia completa)

def make_dense(seed, n=3300, gaps=False):
    """Serie sintética con cascadas densas de crashes (separación 25-260 velas, algunas dentro del cooldown) y, con
    `gaps`, velas faltantes (huecos de datos) repartidas al azar. Los últimos 450 velas quedan quietas (eventos completos)."""
    rng = np.random.default_rng(1000 + seed)
    crashes, t = [], 760 + int(rng.integers(0, 150))
    while t < n - 450:
        crashes.append((t, float(rng.uniform(0.035, 0.13))))
        t += int(rng.integers(25, 260))
    df = make_df(seed, n=n, crashes=tuple(crashes))
    if gaps:
        drop = rng.choice(np.arange(10, n - 1), size=int(n * 0.012), replace=False)
        df = df.drop(df.index[drop])
    return df


class SweepMD(FakeMD):
    """FakeMD cuyo 2.º pedido (con `since`) falla en los pasos `fail_at` (conjunto de timestamps `now`)."""

    def __init__(self, df, fail_at=()):
        super().__init__(df)
        self.fail_at = set(fail_at)
        self._rows = [{"ts": ts.isoformat(), "open": o, "high": h, "low": l, "close": c}   # filas precalculadas
                      for ts, o, h, l, c in zip(df.index, df["open"], df["high"], df["low"], df["close"])]

    async def fetch_ohlcv(self, sym, tf, limit=1000, since=None):
        if since is not None and self.now in self.fail_at:
            return []
        hi = int(self.df.index.searchsorted(self.now, side="right"))      # velas con apertura <= now
        lo = 0 if since is None else int(self.df.index.searchsorted(pd.Timestamp(since, unit="ms", tz="UTC")))
        return self._rows[lo:min(lo + limit, hi)] if since is not None else self._rows[max(0, hi - limit):hi]


def _row_matches(row, r):
    lad, sg = r["ladder"], r["single"]
    assert row["status"] == "closed"
    assert [t["entry_price"] for t in row["tranches"]] == lad["entries"]
    assert row["exit_price"] == lad["exit_px"] and row["exit_reason"] == lad["reason"] and row["mae"] == lad["mae"]
    assert row["ret_deployed_net"] == bt.ladder_ret_deployed(lad["entries"], lad["exit_px"], bt.FEE)
    assert row["ret_alloc_net"] == bt.ladder_ret(lad["entries"], lad["exit_px"], bt.FEE)
    assert row["single_ret_net"] == bt.single_ret(sg["entry"], sg["exit_px"], bt.FEE)


async def sweep_one(df, k0, down=None, fail_frac=0.0, seed=0):
    """run() hora a hora desde la vela k0 hasta el final; `down=(k_ini, n)` = motor caído n velas desde k_ini;
    `fail_frac` = fracción de pasos con el 2.º pedido fallido. Devuelve (filas, ref, start, alertas)."""
    rng = np.random.default_rng(seed)
    n = len(df)
    ks = [k for k in range(k0, n - 1) if not (down and down[0] <= k < down[0] + down[1])]
    fails = {pd.Timestamp(at(df, k)) for k in ks if rng.random() < fail_frac}
    md, db = SweepMD(df, fails), FakeDB()
    for k in ks:
        await go(db, md, k)
    start = pd.Timestamp(_cfg(db, sh.START_KEY)[0]["value"]["start"])
    ref, _ = bt.find_events(df, asset="X")
    ref = {r["ts"]: r for r in ref if r["ts"] > start}
    return db.tables[sh.TABLE], ref, start, db.tables["alerts"]


def check_sweep(rows, ref, alerts, continuous, first_anchor=None):
    got = {pd.Timestamp(r["t1_cross_ts"]): r for r in rows}
    assert len(got) == len(rows)                                       # sin duplicados
    assert set(got) <= set(ref), sorted(set(got) - set(ref))           # ningún evento fantasma
    for t, row in got.items():
        if row["status"] == "open":   # fila abierta cuyo T1 salió de la ventana tras la caída: sin tocar y avisada
            assert row["stale_alerted_at"] and row["exit_price"] is None
            assert [x["entry_price"] for x in row["tranches"]] == ref[t]["ladder"]["entries"][:len(row["tranches"])]
        else:
            _row_matches(row, ref[t])
    _no_overlap(rows)
    ranges = [(pd.Timestamp(a["metadata"]["from"]), pd.Timestamp(a["metadata"]["to"]))
              for a in alerts if a["title"].startswith("[E13] hueco")]
    lost = set(ref) - set(got)
    # todo evento perdido cae en un rango [última vela procesada, ancla) avisado (apertura de su vela de cruce)
    unalerted = [t for t in lost if not any(f <= t - pd.Timedelta(hours=1) < e for f, e in ranges)]
    assert not unalerted, unalerted
    if continuous:   # operación continua: ningún evento posterior a la 1.ª ancla de la serie se pierde
        assert all(ref[t]["i1"] < first_anchor for t in lost), sorted(lost)
    return len(got), len(ref)


SWEEP_SUITE = [(2, True, 0, 0.0, 2300), (2, True, 1100, 0.0, 3300), (5, False, 700, 0.03, 2900)]


@pytest.mark.asyncio
@pytest.mark.parametrize("seed,gaps,down_h,fail_frac,n", SWEEP_SUITE)
async def test_sweep_subset_rows_subset_of_full_history(seed, gaps, down_h, fail_frac, n):
    df = make_dense(seed, n=n, gaps=gaps)
    down = (1300, down_h) if down_h else None
    rows, ref, start, alerts = await sweep_one(df, 1000, down, fail_frac, seed)
    got, want = check_sweep(rows, ref, alerts, continuous=not down and not fail_frac,
                         first_anchor=sh.find_anchor(bt.z24(df["close"])))
    assert want >= 1 and got >= 1

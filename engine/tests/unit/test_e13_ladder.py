"""Tests del backtest E13 (escalonado en capitulación): z24, regla de 72 h, tramos, anti look-ahead, stop, costos,
régimen causal, fechas independientes, guardia de período y corrida única. Series sintéticas, sin red."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("e13", SCRIPTS / "backtest_e13_ladder.py")
e13 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e13)

from src.research import e13_dev  # noqa: E402

N = 500


def flat(n=N, px=100.0):
    return [np.full(n, px) for _ in range(4)]  # o, h, l, c


def zarr(n=N, **at):
    z = np.zeros(n)
    for k, v in at.items():
        z[int(k[1:])] = v
    return z


def frame(n=N, start="2020-01-01"):
    idx = pd.date_range(start, periods=n, freq="h", tz="UTC")
    return pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1.0}, index=idx)


def test_z24_matches_definition():
    rng = np.random.default_rng(3)
    c = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1000))))
    z = e13.z24(c)
    i = 900
    lc = np.log(c)
    sig = lc.diff().iloc[i - 719:i + 1].std() * np.sqrt(24)
    assert z[i] == pytest.approx((lc.iloc[i] - lc.iloc[i - 24]) / sig)
    assert np.isnan(z[100])  # sin 720 velas de historia no hay señal
    # causal: cambiar el futuro no cambia z en i
    c2 = c.copy(); c2.iloc[i + 1:] *= 3
    assert e13.z24(c2)[i] == pytest.approx(z[i])


def test_72h_rule_between_events():
    df = frame()
    # evento 1 en 10 (sin más tramos): termina en 10+72=82; nuevo evento solo desde 82+72=154
    z = zarr(z10=-3.1, z100=-3.2, z153=-3.3, z154=-3.4)
    ev, _ = e13.find_events(df, z)
    assert [e["i1"] for e in ev] == [10, 154]


def test_tranches_in_order_and_only_inside_event():
    o, h, l, c = flat()
    z = zarr(z5=-4.6, z10=-3.1, z15=-4.6, z20=-6.1, z92=-6.5)  # z5 antes del evento; z92 = tras la salida (92)
    r = e13.simulate_ladder(o, l, c, z, 10)
    assert r["entry_idx"] == [11, 16, 21]  # T1, T2, T3 en orden, el −4,5 previo al evento no cuenta
    assert r["exit_idx"] == 20 + 72
    # T2 sin T1 previo no existe; salto directo a -6: los tres tramos en la misma vela, mismo precio
    r2 = e13.simulate_ladder(o, l, c, zarr(z10=-6.2), 10)
    assert r2["entry_idx"] == [11, 11, 11] and r2["exit_idx"] == 10 + 72
    # cruce de T2 dentro de la ventana (en 81 < 82) extiende el evento; en 82 ya no entra
    r3 = e13.simulate_ladder(o, l, c, zarr(z10=-3.1, z81=-4.6), 10)
    assert r3["entry_idx"] == [11, 82] and r3["exit_idx"] == 81 + 72
    r4 = e13.simulate_ladder(o, l, c, zarr(z10=-3.1, z82=-4.6), 10)
    assert r4["entry_idx"] == [11] and r4["exit_idx"] == 82


def test_entry_at_next_open_not_cross_close():
    o, h, l, c = flat()
    c[10] = 100.0; o[11] = 90.0  # el cruce cierra a 100; la apertura siguiente es 90
    r = e13.simulate_ladder(o, l, c, zarr(z10=-3.1), 10)
    assert r["entries"] == [90.0]
    a = e13.simulate_single(o, l, c, 10)
    assert a["entry"] == 90.0
    h7 = e13.simulate_hold7(o, c, 10)
    assert h7["entry"] == 90.0


def test_exit_72h_after_last_tranche_at_close():
    o, h, l, c = flat()
    c[10 + 72] = 111.0; c[20 + 72] = 123.0
    z = zarr(z10=-3.1, z20=-4.6)
    r = e13.simulate_ladder(o, l, c, z, 10)
    assert r["exit_idx"] == 92 and r["exit_px"] == 123.0 and r["reason"] == "tiempo"
    a = e13.simulate_single(o, l, c, 10)  # base a: 72 h tras T1
    assert a["exit_px"] == 111.0
    c[10 + 168] = 150.0
    assert e13.simulate_hold7(o, c, 10)["exit_px"] == 150.0


def test_disaster_stop_on_average_price_with_low():
    o, h, l, c = flat()
    o[16] = 90.0  # T2 entra a 90
    z = zarr(z10=-3.1, z15=-4.6)
    avg = 2 / (1 / 100 + 1 / 90)
    stop = avg * 0.82
    l[30] = stop + 0.5  # no toca
    r = e13.simulate_ladder(o, l, c, z, 10)
    assert r["reason"] == "tiempo"
    l[30] = stop - 0.5  # toca con el low aunque el cierre no lo muestre
    r = e13.simulate_ladder(o, l, c, z, 10)
    assert r["reason"] == "stop" and r["exit_px"] == pytest.approx(stop) and r["exit_idx"] == 30
    assert r["mae"] < -0.18
    # base a: stop sobre el precio de T1
    o2, h2, l2, c2 = flat(); l2[20] = 81.9
    a = e13.simulate_single(o2, l2, c2, 10)
    assert a["reason"] == "stop" and a["exit_px"] == pytest.approx(82.0)


def test_costs_per_tranche():
    assert e13.ladder_ret([100, 100, 100], 100, 0.002) == pytest.approx(-0.002)
    assert e13.ladder_ret_deployed([100, 100, 100], 100, 0.002) == pytest.approx(-0.002)
    assert e13.ladder_ret([100], 100, 0.002) == pytest.approx(-0.002 / 3)  # tramos no ejecutados = 0, costo solo del T1
    assert e13.ladder_ret([100, 100], 100, 0.004) == pytest.approx(-0.004 * 2 / 3)
    assert e13.single_ret(100, 110, 0.002) == pytest.approx(0.098)
    assert e13.ladder_ret([100, 50, 100], 100, 0.0) == pytest.approx((0 + 1.0 + 0) / 3)


def test_deployed_return_is_mean_of_executed_tranches():
    # solo T1: desplegado = retorno de T1 (no 1/3); asignación sí es 1/3
    assert e13.ladder_ret_deployed([100], 110, 0.002) == pytest.approx(0.098)
    assert e13.ladder_ret([100], 110, 0.002) == pytest.approx(0.098 / 3)
    # tres tramos: promedio simple; coincide con asignación cuando están los 3
    ent = [100.0, 90.0, 80.0]
    exp = np.mean([110 / p - 1 - 0.002 for p in ent])
    assert e13.ladder_ret_deployed(ent, 110, 0.002) == pytest.approx(exp)
    assert e13.ladder_ret(ent, 110, 0.002) == pytest.approx(exp)
    # dos tramos
    assert e13.ladder_ret_deployed([100, 50], 100, 0.0) == pytest.approx(0.5)
    assert e13.ladder_ret([100, 50], 100, 0.0) == pytest.approx(1.0 / 3)
    # stop: todos salen al precio del stop sobre el precio medio
    o, h, l, c = flat(); o[16] = 90.0; l[30] = 0.0
    r = e13.simulate_ladder(o, l, c, zarr(z10=-3.1, z15=-4.6), 10)
    assert r["reason"] == "stop"
    exp = np.mean([r["exit_px"] / p - 1 - 0.002 for p in r["entries"]])
    assert e13.ladder_ret_deployed(r["entries"], r["exit_px"], 0.002) == pytest.approx(exp)


def _hourly(n_days=200, seed=5):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n_days * 24, freq="h", tz="UTC")
    c = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.003, len(idx)))), index=idx)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0})


def test_regime_uses_no_future_data():
    df = _hourly()
    ts = pd.Timestamp("2020-05-01 10:00", tz="UTC")
    full = e13.regime_at(e13.daily_regime(df), ts)
    cut = df[df.index < ts]
    assert e13.regime_at(e13.daily_regime(cut), ts) == full
    df2 = df.copy(); df2.loc[df2.index >= ts, ["open", "high", "low", "close"]] *= 5  # futuro distinto
    assert e13.regime_at(e13.daily_regime(df2), ts) == full
    # un día incompleto (el de la entrada) no entra
    reg = e13.daily_regime(df)
    day = pd.Timestamp("2020-05-01", tz="UTC")
    assert reg.index.max() >= day
    assert e13.regime_at(reg, ts) == reg[reg.index == day - pd.Timedelta(days=1)].iloc[0]


def test_independent_dates_btc_eth_within_24h():
    t0 = pd.Timestamp("2021-01-01", tz="UTC")
    mk = lambda a, h: {"asset": a, "ts": t0 + pd.Timedelta(hours=h)}
    ev = [mk("BTC", 0), mk("ETH", 20), mk("BTC", 200), mk("ETH", 230), mk("ETH", 500)]
    assert e13.independent_dates(ev) == [0, 0, 1, 2, 3]


def test_guard_rejects_data_after_cutoff():
    ok = frame(10, "2024-11-29")
    e13.assert_no_future(ok)
    bad = frame(60, "2024-11-29")  # llega a diciembre
    with pytest.raises(ValueError):
        e13.assert_no_future(bad)


def test_load_symbol_rejects_cached_future(tmp_path):
    frame(60, "2024-11-29").to_pickle(tmp_path / "binance_1h_BTCUSDT_20170817_20241130.pkl")
    with pytest.raises(ValueError):
        e13.load_symbol("BTCUSDT", tmp_path)


def test_job_does_not_run_if_json_exists(tmp_path):
    res = tmp_path / "e13_dev.json"; script = tmp_path / "s.py"; script.write_text("")
    assert e13_dev.e13_due(res, script) == (True, "ok")
    res.write_text("{}")
    assert e13_dev.e13_due(res, script) == (False, "resultado ya existe")
    assert e13_dev.e13_due(tmp_path / "x.json", tmp_path / "nope.py") == (False, "falta el script")


def test_run_once_skips_when_result_exists(monkeypatch, tmp_path):
    import asyncio
    res = tmp_path / "e13_dev.json"; res.write_text("{}")
    monkeypatch.setattr(e13_dev, "RESULT", res)
    called = []
    monkeypatch.setattr(e13_dev, "_run_sync", lambda: called.append(1) or True)
    assert asyncio.run(e13_dev.run_once_if_due()) is False and not called


def _fake_events(deltas, start="2019-01-01"):
    ev = []
    t0 = pd.Timestamp(start, tz="UTC")
    for k, d in enumerate(deltas):
        ev.append({"asset": "BTCUSDT", "ts": t0 + pd.Timedelta(days=30 * k), "i1": k, "z": -3.1,
                   "regime": "alcista" if k % 2 else "bajista",
                   "ladder": {"entries": [100.0] * 3, "exit_px": 100 * (1 + d), "reason": "tiempo", "mae": -0.05},
                   "single": {"entry": 100.0, "exit_px": 100.0, "reason": "tiempo", "mae": -0.05},
                   "hold7": {"entry": 100.0, "exit_px": 101.0}})
    return ev


def test_verdict_pass_reject_inconclusive():
    r = e13.evaluate(_fake_events([0.05 + 0.001 * k for k in range(25)]), boots=2000)
    assert r["n_dates"] == 25 and r["verdict"] == "pasa_a_sombra" and r["H1"]["p"] < e13.ALPHA
    r = e13.evaluate(_fake_events([0.05] * 10), boots=2000)
    assert r["verdict"] == "no_concluyente"  # < 20 fechas
    r = e13.evaluate(_fake_events([-0.05 + 0.001 * k for k in range(25)]), boots=2000)
    assert r["verdict"] == "rechazado"
    assert r["variants"]["fee020"]["b"]["mean_pct"] == 0
    assert set(r["by_regime"]) >= {"alcista", "bajista"} and len(r["by_half"]) == 2


def test_bootstrap_is_deterministic_with_seed_13():
    ev = _fake_events([0.02 * (-1) ** k + 0.01 for k in range(30)])
    a = e13.evaluate(ev, boots=1000)
    b = e13.evaluate(ev, boots=1000)
    assert a["H1"]["p"] == b["H1"]["p"] and e13.SEED == 13 and e13.B == 10_000


def _partial_events(rets, entries_n):
    """Eventos con retorno de T1 igual al de la base a (single); el escalonado ejecuta entries_n tramos."""
    ev = _fake_events([0.0] * len(rets))
    for e, d, k in zip(ev, rets, entries_n):
        e["ladder"]["entries"] = [100.0] * k
        e["ladder"]["exit_px"] = 100 * (1 + d)
        e["single"]["exit_px"] = 100 * (1 + d)
    return ev


def test_verdict_and_halves_use_deployed_metric():
    # solo T1 en todos los eventos, mismo retorno que la base a: delta desplegado = 0 -> no pasa.
    # Con la métrica de asignación (1/3) el delta seria negativo/positivo segun signo; aqui probamos que decide la desplegada.
    ev = _partial_events([0.05 + 0.001 * k for k in range(25)], [1] * 25)
    r = e13.evaluate(ev, boots=2000)
    assert r["variants"]["fee020"]["lad"]["mean_pct"] == pytest.approx(r["variants"]["fee020"]["a"]["mean_pct"])
    assert r["H1"]["delta_mean_pct"] == pytest.approx(0.0, abs=1e-9)
    assert r["verdict"] == "rechazado" and r["metric_primary"] == "deployed"
    # H2 y peor evento y mitades también sobre desplegado
    assert r["H2"]["mean_pct"] == pytest.approx(r["variants"]["fee020"]["lad"]["mean_pct"] - 0.0)
    assert r["variants"]["fee020"]["lad"]["worst_pct"] == pytest.approx(r["variants"]["fee020"]["a"]["worst_pct"])
    assert all(abs(h["delta_mean_pct"]) < 1e-9 for h in r["by_half"].values())
    # secundaria sigue siendo la de asignación (1/3) y no decide
    sec = r["secondary_allocation"]["ladder_allocation"]["mean_pct"]
    assert sec == pytest.approx(r["variants"]["fee020"]["lad"]["mean_pct"] / 3, rel=1e-6)
    assert sec == pytest.approx(r["variants"]["fee020"]["lad_alloc"]["mean_pct"])


def test_registry_and_json_record_prereg_version(tmp_path, monkeypatch):
    monkeypatch.setattr(e13, "SYMBOLS", ["BTCUSDT"])
    monkeypatch.setattr(e13, "load_symbol", lambda s, d=None: frame(100))
    reg = tmp_path / "reg.jsonl"
    res = e13.run(tmp_path, reg, boots=10)
    import json as _j
    row = _j.loads(reg.read_text().splitlines()[-1])
    assert row["prereg_version"] == "1.1" and res["prereg_version"] == "1.1"
    assert _j.loads((tmp_path / "e13_dev.json").read_text())["prereg_version"] == "1.1"


# ---------------------------------------------------------------- correcciones del validador
def _mini_run(monkeypatch, tmp_path, **kw):
    monkeypatch.setattr(e13, "SYMBOLS", ["BTCUSDT"])
    monkeypatch.setattr(e13, "load_symbol", lambda s, d=None: frame(100))
    return e13.run(tmp_path, tmp_path / "reg.jsonl", boots=10, **kw)


def test_registry_default_is_ignored_data_path_not_docs():
    assert e13.REGISTRY == e13.ENGINE / "data" / "trial_registry.jsonl"
    assert "docs" not in e13.REGISTRY.parts


def test_automatic_run_does_not_write_into_docs(tmp_path, monkeypatch):
    docs = e13.ENGINE / "docs"
    before = {p: p.stat().st_mtime_ns for p in docs.rglob("*") if p.is_file()}
    monkeypatch.setattr(e13, "REGISTRY", tmp_path / "data" / "trial_registry.jsonl")
    monkeypatch.setattr(e13, "SYMBOLS", ["BTCUSDT"])
    monkeypatch.setattr(e13, "load_symbol", lambda s, d=None: frame(100))
    e13.run(tmp_path, boots=10)  # registry por defecto (monkeypatcheado a tmp para no tocar el real)
    assert (tmp_path / "data" / "trial_registry.jsonl").exists()
    after = {p: p.stat().st_mtime_ns for p in docs.rglob("*") if p.is_file()}
    assert before == after


def test_run_timeout_and_nonzero_exit_are_captured_in_job(monkeypatch, tmp_path):
    import asyncio
    import subprocess
    from src.orchestrator import jobs
    monkeypatch.setattr(e13_dev, "RESULT", tmp_path / "e13_dev.json")
    monkeypatch.setattr(e13_dev, "RUN_ERR", tmp_path / "err.log")
    script = tmp_path / "s.py"; script.write_text("")
    monkeypatch.setattr(e13_dev, "SCRIPT", script)
    # timeout
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(e13_dev.subprocess, "run", boom)
    assert e13_dev._run_sync() is False
    asyncio.run(jobs.run_e13_dev())  # no propaga
    # código de salida != 0
    monkeypatch.setattr(e13_dev.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 3, stdout="o", stderr="e"))
    assert e13_dev._run_sync() is False
    assert "e" in (tmp_path / "err.log").read_text()
    asyncio.run(jobs.run_e13_dev())


def test_corrupt_cache_is_deleted_and_redownloaded_once(tmp_path, monkeypatch):
    f = tmp_path / "binance_1h_BTCUSDT_20170817_20241130.pkl"
    f.write_bytes(b"basura no pickle")
    calls = []
    monkeypatch.setattr(e13, "_download", lambda s: calls.append(s) or frame(60, "2024-11-01"))
    df = e13.load_symbol("BTCUSDT", tmp_path)
    assert calls == ["BTCUSDT"] and len(df) == 60
    assert len(pd.read_pickle(f)) == 60  # reescrita bien
    assert not list(tmp_path.glob("*.tmp*"))


def test_cache_write_is_atomic_via_replace(tmp_path, monkeypatch):
    monkeypatch.setattr(e13, "_download", lambda s: frame(10, "2024-11-01"))
    seen = []
    real = e13.os.replace
    monkeypatch.setattr(e13.os, "replace", lambda a, b: seen.append((Path(a).name, Path(b).name)) or real(a, b))
    e13.load_symbol("ETHUSDT", tmp_path)
    assert seen and seen[0][0] != seen[0][1] and ".tmp" in seen[0][0]


def test_lockfile(tmp_path):
    import os
    import time as _t
    lk = tmp_path / "e13_dev.lock"
    assert e13.acquire_lock(lk) is True
    assert e13.acquire_lock(lk) is False  # fresco: no lanzar
    old = _t.time() - 5 * 3600
    os.utime(lk, (old, old))
    assert e13.acquire_lock(lk) is True  # viejo: se reemplaza
    assert _t.time() - lk.stat().st_mtime < 60
    e13.release_lock(lk)
    assert not lk.exists()


def test_download_respects_end_time(monkeypatch):
    import io
    import json as _j
    urls = []

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(url):
        urls.append(url)
        return R(_j.dumps([[1_500_000_000_000, "1", "2", "0.5", "1.5", "10"]]).encode())
    monkeypatch.setattr(e13, "_open", fake_open)
    monkeypatch.setattr(e13, "PAUSE_S", 0)
    df = e13._download("BTCUSDT")
    end = int(e13.END_EXCLUSIVE.timestamp() * 1000) - 1
    assert urls and all(f"endTime={end}" in u for u in urls) and len(df) == 1


def test_count_gaps_and_json_reports_it(tmp_path, monkeypatch):
    df = frame(10)
    assert e13.count_gaps(df) == 0
    assert e13.count_gaps(df.drop(df.index[[3, 4, 7]])) == 2  # dos huecos > 1 h
    res = _mini_run(monkeypatch, tmp_path)
    assert res["data_gaps_gt_1h"] == {"BTCUSDT": 0}
    import json as _j
    assert _j.loads((tmp_path / "e13_dev.json").read_text())["data_gaps_gt_1h"] == {"BTCUSDT": 0}


class FakeDB:
    def __init__(self, fail=False):
        self.rows, self.fail = [], fail

    async def insert(self, table, data):
        if self.fail:
            raise RuntimeError("supabase caido")
        self.rows.append((table, data))
        return {}


def test_alert_insert_category_research_and_failure_does_not_break_run(tmp_path, monkeypatch):
    db = FakeDB()
    res = _mini_run(monkeypatch, tmp_path, notify=lambda r: e13.post_alert(r, db))
    (table, row), = db.rows
    assert table == "alerts" and row["category"] == "research" and row["level"] == "info"
    assert row["message"].startswith("E13 dev: ") and "fechas=" in row["message"] and "escalonado=" in row["message"]
    assert row["metadata"]["verdict"] == res["verdict"]
    # db que falla: post_alert devuelve False y la corrida termina igual
    bad = FakeDB(fail=True)
    assert e13.post_alert(res, bad) is False
    tmp2 = tmp_path / "b"
    res2 = _mini_run(monkeypatch, tmp2, notify=lambda r: e13.post_alert(r, bad))
    assert (tmp2 / "e13_dev.json").exists() and res2["verdict"]


def test_run_order_json_before_alert(tmp_path, monkeypatch):
    seen = {}
    _mini_run(monkeypatch, tmp_path, notify=lambda r: seen.update(json=(tmp_path / "e13_dev.json").exists(),
                                                                  log=(tmp_path / "e13_dev.log").exists()))
    assert seen == {"json": True, "log": True}

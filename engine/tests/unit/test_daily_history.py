import pandas as pd

from src.research import daily_history as dh


def test_complete_bars_drops_today():
    idx = pd.date_range("2026-11-29", periods=5, freq="D")  # 29,30,1,2,3 dic
    df = pd.DataFrame({"Close": range(5)}, index=idx)
    out = dh.complete_bars(df, now=pd.Timestamp("2026-12-03 13:00", tz="UTC"))
    assert out.index.max() == pd.Timestamp("2026-12-02")
    assert len(out) == 4


def _universe_files(tmp_path):
    for s in dh.UNIVERSE:
        (tmp_path / f"{s}_1d.pkl").write_bytes(b"x")


def test_backtest_due_requires_all_data(tmp_path, monkeypatch):
    script = tmp_path / "bt.py"; script.write_text("")
    monkeypatch.setattr(dh.importlib.util, "find_spec", lambda name: object())
    ok, why = dh.backtest_due(tmp_path, tmp_path / "res.json", script)
    assert not ok and "faltan datos" in why
    _universe_files(tmp_path)
    ok, _ = dh.backtest_due(tmp_path, tmp_path / "res.json", script)
    assert ok


def test_backtest_due_runs_only_once(tmp_path, monkeypatch):
    script = tmp_path / "bt.py"; script.write_text("")
    _universe_files(tmp_path)
    monkeypatch.setattr(dh.importlib.util, "find_spec", lambda name: object())
    res = tmp_path / "res.json"; res.write_text("{}")
    ok, why = dh.backtest_due(tmp_path, res, script)
    assert not ok and why == "resultado ya existe"


def test_backtest_due_needs_sklearn(tmp_path, monkeypatch):
    script = tmp_path / "bt.py"; script.write_text("")
    _universe_files(tmp_path)
    monkeypatch.setattr(dh.importlib.util, "find_spec", lambda name: None)
    ok, why = dh.backtest_due(tmp_path, tmp_path / "res.json", script)
    assert not ok and "scikit-learn" in why


def test_job_never_passes_final():
    import inspect
    assert "--final" not in inspect.getsource(dh._run_backtest_sync).replace("# sin --final, a propósito", "")

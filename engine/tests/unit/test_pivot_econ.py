"""Tests del backtest económico de pivotes: causalidad de observables, ejecución sin look-ahead, costos y stop."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("bpe", SCRIPTS / "backtest_pivot_econ.py")
bpe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bpe)
import study_pivots as sp  # noqa: E402


def _walk(n=900, seed=1):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n)))
    idx = pd.date_range("2018-01-01", periods=n, freq="D")
    return pd.DataFrame({"Open": np.r_[c[0], c[:-1]], "High": c * 1.01, "Low": c * 0.99, "Close": c,
                         "Volume": rng.uniform(1e3, 2e3, n)}, index=idx)


def test_features_are_causal():
    df = _walk()
    full = sp.features(df)
    t = 600
    trunc = sp.features(df.iloc[: t + 1])
    a, b = full.iloc[t].to_numpy(float), trunc.iloc[t].to_numpy(float)
    assert np.allclose(a, b, equal_nan=True)


def test_enter_executes_next_open_with_cost():
    n = 6
    o = np.array([10, 10, 11, 12, 12, 12.0]); c = np.array([10, 10.5, 11.5, 12, 12, 12.0])
    h, l = c + 0.1, np.full(n, 9.5)
    enter = np.zeros(n, bool); enter[1] = True      # señal al cierre de 1 → entra en apertura de 2 (11)
    exit_ = np.zeros(n, bool); exit_[3] = True      # señal al cierre de 3 → sale en apertura de 4 (12)
    stop = np.full(n, 9.0)
    _, tr, _ = bpe.simulate(o, h, l, c, enter, stop, exit_, 0.001)
    assert len(tr) == 1 and tr[0][0] == 2 and tr[0][1] == 4
    assert abs(tr[0][2] - (12 * 0.999 / (11 * 1.001) - 1)) < 1e-12


def test_stop_intraday_and_gap():
    o = np.array([10, 10, 10, 8.0, 10]); c = np.array([10, 10, 10, 8.5, 10.0])
    h, l = c + 0.1, np.array([9.9, 9.9, 9.5, 7.9, 9.9])
    enter = np.array([True, False, False, False, False]); stop = np.full(5, 9.0)
    _, tr, _ = bpe.simulate(o, h, l, c, enter, stop, np.zeros(5, bool), 0.0)
    assert tr[0][3] == "stop" and tr[0][1] == 3
    assert abs(tr[0][2] - (8.0 / 10 - 1)) < 1e-12   # abre por debajo del stop → sale a la apertura


def test_no_entry_if_opens_below_stop():
    o = np.array([10, 8.0, 8, 8.0]); c = np.array([10, 8.5, 8, 8.0]); h, l = c + .1, c - .1
    enter = np.array([True, False, False, False]); stop = np.full(4, 9.0)
    _, tr, _ = bpe.simulate(o, h, l, c, enter, stop, np.zeros(4, bool), 0.0)
    assert tr == []


def test_daily_returns_compound_to_trade_return():
    o = np.array([10, 10, 11, 12, 12.0]); c = np.array([10, 10.5, 11.5, 12.5, 12.0]); h, l = c + .1, np.full(5, 9.0)
    enter = np.array([True, False, False, False, False]); exit_ = np.array([False, False, False, True, False])
    d, tr, _ = bpe.simulate(o, h, l, c, enter, np.full(5, 9.0), exit_, 0.001)
    assert abs(np.prod(1 + d) - (1 + tr[0][2])) < 1e-12

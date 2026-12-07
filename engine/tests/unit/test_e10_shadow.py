from datetime import datetime, timezone

import numpy as np
import pandas as pd

from src.research import e10_shadow as e10


def _df(rets, start="2025-01-01", p0=100.0):
    close = p0 * np.cumprod(1 + np.asarray(rets))
    return pd.DataFrame({"Close": close}, index=pd.date_range(start, periods=len(rets), freq="D"))


def _base(n=200, drift=0.0, seed=1):
    rng = np.random.default_rng(seed)
    return list(rng.normal(drift, 0.02, n))


def test_detects_synthetic_event_in_downtrend():
    df = _df(_base(drift=-0.004) + [-0.15])
    ev = e10.detect_event(df)
    assert ev is not None
    assert ev["z"] <= -2.5
    assert abs(ev["b"] - 1.5 * ev["std60"] * 7 ** 0.5) < 1e-12
    assert ev["target"] < ev["close"] < ev["stop"]


def test_no_event_in_uptrend():
    df = _df(_base(drift=0.004) + [-0.15])
    assert e10.detect_event(df) is None


def test_no_event_when_z_above_threshold():
    df = _df(_base(drift=-0.004) + [-0.005])
    assert e10.detect_event(df) is None


def test_z_independent_of_future_bars():
    rets = _base(drift=-0.004) + [-0.15]
    base = e10.detect_event(_df(rets))
    rng = np.random.default_rng(9)
    ext = _df(rets + list(rng.normal(0, 0.05, 30)))
    cut = e10.detect_event(ext.iloc[: len(rets)])
    assert base is not None and cut is not None
    assert base["z"] == cut["z"] and base["std60"] == cut["std60"]


def test_too_short_history():
    assert e10.detect_event(_df([-0.1] * 20)) is None


def test_late_flag():
    now = datetime(2026, 12, 7, 0, 50, tzinfo=timezone.utc)
    assert not e10.is_late("2026-12-06", now)
    assert e10.is_late("2026-12-05", now)

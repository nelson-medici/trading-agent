"""Pronóstico de horizonte y su evaluación terminal."""
import numpy as np

from src.forecast.horizon import forecast, describe_regime, HORIZONS_DAYS
from src.predictions.evaluator import judge_terminal


def _series(n=3000, drift=0.0008, vol=0.03, seed=1):
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(rng.normal(drift, vol, n)))


def test_forecast_returns_all_horizons_with_valid_shapes():
    fcs = forecast(_series())
    assert [f.horizon_days for f in fcs] == list(HORIZONS_DAYS)
    for f in fcs:
        assert 0.0 <= f.p_up <= 1.0
        assert f.p10_mult <= f.median_mult <= f.p90_mult
        assert f.n >= 120 and f.episodes >= 1


def test_positive_drift_gives_p_up_above_half_at_long_horizon():
    fcs = forecast(_series(drift=0.002, vol=0.02))
    f365 = next(f for f in fcs if f.horizon_days == 365)
    assert f365.p_up > 0.8 and f365.median_mult > 1.5


def test_zero_drift_gives_p_up_near_half():
    fcs = forecast(_series(n=6000, drift=0.0, vol=0.02, seed=3))
    f30 = next(f for f in fcs if f.horizon_days == 30)
    assert 0.35 < f30.p_up < 0.65


def test_regime_detection_deep_drawdown():
    s = np.concatenate([np.linspace(100, 200, 500), np.linspace(200, 80, 200)])
    bucket, mom = describe_regime(s)
    assert bucket == "dd>=50%" and mom == "mom-"


def test_conditioning_falls_back_when_regime_is_rare():
    # Serie casi monótona: casi nunca hay dd>=50%, así que al forzar ese régimen debe relajar la condición
    s = np.concatenate([np.linspace(100, 1000, 2000), np.linspace(1000, 400, 50)])
    fcs = forecast(s)
    assert fcs and all(f.conditioning in ("incondicional", "dd>=50%", "dd>=50% & mom-") for f in fcs)
    assert any(f.conditioning == "incondicional" for f in fcs)


def test_insufficient_history_returns_empty():
    assert forecast(_series(n=300)) == []


def test_judge_terminal():
    assert judge_terminal("bullish", 100, 140, [0.5, 3.1]) == ("correct", True)
    assert judge_terminal("bullish", 100, 40, [0.5, 3.1]) == ("wrong", False)
    assert judge_terminal("bearish", 100, 90, None) == ("correct", None)
    assert judge_terminal("bullish", 100, 100.2, [0.9, 1.1]) == ("partial", True)
    # tocar x0.5 en el camino no importa: solo cuenta el final
    assert judge_terminal("bullish", 100, 101, [0.5, 3.1])[0] == "correct"

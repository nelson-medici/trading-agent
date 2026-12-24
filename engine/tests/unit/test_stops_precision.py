"""Los niveles de las predicciones no se redondean: en monedas de < 1 USD el redondeo invertía el stop."""
from datetime import datetime, timedelta, timezone

import pytest

from src.predictions import evaluator
from src.risk.stops import compute_rr_ratio, compute_stop_target

# (precio, atr) de monedas reales del universo
CASES = [(3.89e-6, 6e-8), (0.02932, 0.0006), (0.04906, 0.0007), (0.0992, 0.002), (0.2848, 0.0018),
         (5.772, 0.09), (74.5, 1.1), (45000.0, 600.0)]


@pytest.mark.parametrize("price,atr", CASES)
def test_long_levels_on_the_right_side_and_exact(price, atr):
    stop, target = compute_stop_target(price, atr)
    assert 0 < stop < price < target
    assert price - stop == pytest.approx(2 * atr)
    assert target - price == pytest.approx(4 * atr)


@pytest.mark.parametrize("price,atr", CASES)
def test_short_levels_on_the_right_side_and_exact(price, atr):
    stop, target = compute_stop_target(price, atr, side="SHORT")
    assert 0 < target < price < stop
    assert stop - price == pytest.approx(2 * atr)
    assert price - target == pytest.approx(4 * atr)


@pytest.mark.parametrize("price,atr", CASES)
def test_rr_of_exact_two_passes_threshold(price, atr):
    stop, target = compute_stop_target(price, atr)
    assert compute_rr_ratio(price, stop, target) == 2.0


def test_rr_below_two_still_fails():
    stop, target = compute_stop_target(0.05, 0.001, target_multiplier=3.9)
    assert compute_rr_ratio(0.05, stop, target) < 2.0


def test_rr_zero_risk():
    assert compute_rr_ratio(1.0, 1.0, 2.0) == 0.0


async def test_doge_rise_is_not_wrong(monkeypatch):
    """Caso real DOGE 2026-12-23 18:15 UTC: +1,45 % en 4 h calificada 'wrong' por stop 0,05 sobre un precio de 0,04906."""
    now = datetime(2026, 12, 23, 23, 0, tzinfo=timezone.utc)
    start = now - timedelta(hours=4, minutes=30)
    stop, target = compute_stop_target(0.04906, 0.0007)
    candles = [{"ts": (start + timedelta(hours=1)).isoformat(), "open": 0.04906, "high": 0.0499,
                "low": 0.04907, "close": 0.04977}]
    saved = {}

    async def fake_candles(*a, **k):
        return candles

    async def fake_update(db, pid, update):
        saved.update(update)

    monkeypatch.setattr(evaluator, "_window_candles", fake_candles)
    monkeypatch.setattr(evaluator, "_update_prediction", fake_update)
    pred = {"id": "x", "symbol": "DOGE/USDT", "bias": "bullish", "price_at_prediction": 0.04906,
            "predicted_at": start.isoformat(), "eval_window_hours": 4, "expected_stop": stop,
            "expected_target": target, "context": {}}
    assert await evaluator._evaluate_one(None, pred, now) == 1
    assert saved["status"] == "correct" and saved["hit_stop"] is False

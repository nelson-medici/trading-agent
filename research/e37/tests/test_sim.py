import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import sim
from klines import Candles

T0 = 1_800_000_000_000 - (1_800_000_000_000 % 86400_000)  # medianoche UTC


def mk(prices):
    """prices: lista de (o,h,l,c) por minuto desde T0."""
    return Candles([(T0 + i * 60_000, *p) for i, p in enumerate(prices)])


def flat(px, n):
    return [(px, px, px, px)] * n


LONG = {"kind": "fixed", "symbol": "XYZUSDT", "side": "long", "entry_lo": 9.9, "entry_hi": 10.0, "targets": [10.5, 11.0], "stop": 9.5}


def test_market_entry_tp1_p1():
    cd = mk(flat(10.0, 2) + [(10.0, 10.6, 9.9, 10.5)] + flat(10.5, 5))
    r = sim.simulate_fixed(LONG, cd, T0, "P1")
    assert r["status"] == "closed" and r["tp1_hit"]
    entry = 10.0 * (1 + 0.0005)
    exp = 10.5 / entry - 1 - sim.TAKER - sim.MAKER
    assert abs(r["ret"] - exp) < 1e-12


def test_same_candle_tp_and_stop_counts_stop():
    cd = mk(flat(10.0, 2) + [(10.0, 10.6, 9.4, 10.0)] + flat(10.0, 3))
    r = sim.simulate_fixed(LONG, cd, T0, "P1")
    assert r["status"] == "closed" and not r["tp1_hit"] and r["reasons"] == ["stop"]
    assert r["ret"] < -0.05


def test_limit_needs_trade_through():
    cd = mk(flat(10.3, 2) + [(10.3, 10.3, 9.995, 10.1)] + flat(10.1, 3))  # toca 10.0 pero no atraviesa 0.1 %
    r = sim.simulate_fixed(LONG, cd, T0, "P1")
    assert r["status"] == "pending"
    cd = mk(flat(10.3, 2) + [(10.3, 10.3, 9.98, 10.1)] + [(10.1, 10.6, 10.1, 10.5)] + flat(10.5, 2))
    r = sim.simulate_fixed(LONG, cd, T0, "P1")
    assert r["status"] == "closed" and r["tp1_hit"] and abs(r["entry_px"] - 10.0) < 1e-12


def test_target_before_fill_not_filled():
    cd = mk(flat(10.3, 2) + [(10.3, 10.6, 10.3, 10.5)] + flat(10.0, 3))
    assert sim.simulate_fixed(LONG, cd, T0, "P1")["status"] == "not_filled"


def test_p2_split_and_horizon():
    n = sim.HORIZON_MIN + 10
    cd = mk(flat(10.0, 2) + [(10.0, 10.6, 10.0, 10.5)] + flat(10.4, n))
    r = sim.simulate_fixed(LONG, cd, T0, "P2")
    assert r["status"] == "closed" and r["reasons"] == ["horizon", "tp"]


def test_pending_when_data_ends():
    cd = mk(flat(10.0, 5))
    assert sim.simulate_fixed(LONG, cd, T0, "P1")["status"] == "pending"


def test_short_symmetric():
    sig = {"kind": "fixed", "symbol": "XYZUSDT", "side": "short", "entry_lo": 10.0, "entry_hi": 10.1, "targets": [9.5], "stop": 10.5}
    cd = mk(flat(10.05, 2) + [(10.05, 10.05, 9.4, 9.6)] + flat(9.6, 2))
    r = sim.simulate_fixed(sig, cd, T0, "P1")
    entry = 10.05 * (1 - 0.0005)
    assert r["tp1_hit"] and abs(r["ret"] - (-(9.5 / entry - 1) - sim.TAKER - sim.MAKER)) < 1e-12


def test_conditional_trigger_and_tf_stop():
    sig = {"kind": "conditional", "symbol": "XYZUSDT", "side": "long", "trigger": 10.0, "targets": [11.0], "stop": 9.0, "stop_tf": "4h"}
    # 60 min debajo del gatillo, la vela 1h cierra en 10.2 -> entra en el minuto 60
    pre = flat(9.8, 59) + [(9.8, 10.2, 9.8, 10.2)]
    # luego cae: el mínimo atraviesa 9.0 intrabar pero el cierre 4h (minuto 239) queda en 9.2 -> no stop
    mid = [(10.2, 10.2, 8.9, 9.2)] + flat(9.2, 178) + [(9.2, 9.2, 9.2, 9.2)]
    # en la vela que cierra 8h (minuto 479) cierra en 8.8 -> stop por cierre 4h
    post = flat(9.2, 239) + [(9.2, 9.2, 8.8, 8.8)] + flat(8.8, 5)
    cd = mk(pre + mid + post)
    r = sim.simulate_conditional(sig, cd, T0 - 30_000)
    assert r["status"] == "closed" and r["reasons"] == ["stop"]
    assert r["fill_t"] == T0 + 60 * 60_000
    assert abs(r["ret"] - (8.8 * (1 - 0.0005) / (10.2 * 1.0005) - 1 - 2 * sim.TAKER)) < 1e-12


def test_conditional_invalidated_before_trigger():
    sig = {"kind": "conditional", "symbol": "XYZUSDT", "side": "long", "trigger": 10.0, "targets": [11.0], "stop": 9.0, "stop_tf": "1d"}
    cd = mk(flat(9.5, 59) + [(9.5, 9.5, 8.9, 8.95)] + flat(10.5, 100))
    assert sim.simulate_conditional(sig, cd, T0 - 30_000)["status"] == "not_filled"


def test_week_boundary():
    # 2026-12-21 es lunes
    from datetime import datetime, timezone
    t = int(datetime(2026, 12, 21, tzinfo=timezone.utc).timestamp() * 1000)
    assert sim.tf_boundary(t, "1w") and not sim.tf_boundary(t + 86400_000, "1w")


def test_data_gap_invalidates():
    rows = [(T0 + i * 60_000, 10.0, 10.0, 10.0, 10.0) for i in range(5)] + [(T0 + (5 + 600) * 60_000, 10.0, 10.0, 10.0, 10.0)]
    from klines import Candles
    r = sim.simulate_fixed(LONG, Candles(rows), T0, "P1")
    assert r["status"] == "data_gap"


def test_entry_raw_and_fee_reported():
    cd = mk(flat(10.0, 2) + [(10.0, 10.6, 9.9, 10.5)] + flat(10.5, 5))
    r = sim.simulate_fixed(LONG, cd, T0, "P1")
    assert abs(r["entry_raw"] - 10.0) < 1e-12 and r["fee_in"] == sim.TAKER


def test_prospective_rules():
    import resolve
    base = {"msg_ev": "new", "posted_at": "2026-12-18T10:00:00+00:00", "seen_at": "2026-12-18T10:09:00+00:00"}
    st = "2026-12-17T15:00:00+00:00"
    assert resolve.prospective(base, st) == (True, "")
    assert resolve.prospective(dict(base, edited_flag=True), st)[0] is False
    assert resolve.prospective(dict(base, seen_at="2026-12-18T12:30:00+00:00"), st)[1] == "capturada tarde"
    assert resolve.prospective(dict(base, backfill=True), st)[1] == "backfill"
    assert resolve.prospective(dict(base, posted_at=None), st)[1] == "sin fecha"

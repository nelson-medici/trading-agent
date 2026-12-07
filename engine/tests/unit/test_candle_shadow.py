import importlib.util
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.research import candle_shadow as cs

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_spec = importlib.util.spec_from_file_location("e12_report", SCRIPTS / "candle_shadow_report.py")
rep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rep)

NOW = datetime(2026, 12, 7, 6, 0, 40, tzinfo=timezone.utc)


# ------------------------------------------------------------------ constructores de velas

def _mk(bars, end_open="2026-12-07 05:55", tf="5m"):
    """bars: lista de (o, h, l, c); la última vela abre en `end_open`."""
    idx = pd.date_range(end=pd.Timestamp(end_open, tz="UTC"), periods=len(bars), freq=tf.replace("m", "min"))
    return pd.DataFrame(bars, columns=["open", "high", "low", "close"], index=idx).assign(volume=1.0)


def _base(trend, n=40, p0=100.0, spike=None):
    """Velas de rango 1,0 (ATR ~ 1). trend=-1 baja 0,1 por vela, +1 sube. spike=(idx_desde_el_final, 'low'|'high', valor)."""
    bars, p = [], p0
    for _ in range(n):
        o, c = p, p + 0.1 * trend
        bars.append([o, max(o, c) + 0.45, min(o, c) - 0.45, c])
        p = c
    if spike:
        k, side, v = spike
        bars[-k][2 if side == "low" else 1] = v
    return bars


def _pat(trend, last, spike=None):
    base = _base(trend, spike=spike)
    P = base[-1][3]
    bars = base + [[P + a, P + b, P + c_, P + d] for a, b, c_, d in last]
    return _mk([tuple(b) for b in bars])


def _names(df):
    return {p["pattern"] for p in cs.detect_patterns(df)}


# (nombre, tendencia base, velas finales como (o,h,l,c) relativos a P)
POS = {
    "ENGULF_BULL": (-1, [(0, 0.05, -0.65, -0.6), (-0.7, 0.2, -0.75, 0.1)]),
    "ENGULF_BEAR": (+1, [(0, 0.65, -0.05, 0.6), (0.7, 0.75, -0.2, -0.1)]),
    "HAMMER": (-1, [(0, 0.12, -0.9, 0.1)]),
    "SHOOTING_STAR": (+1, [(0, 0.9, -0.12, -0.1)]),
    "MORNING_STAR": (-1, [(0, 0.1, -0.9, -0.8), (-0.9, -0.8, -0.95, -0.85), (-0.85, -0.25, -0.9, -0.3)]),
    "EVENING_STAR": (+1, [(0, 0.9, -0.1, 0.8), (0.9, 0.95, 0.8, 0.85), (0.85, 0.9, 0.25, 0.3)]),
    "THREE_SOLDIERS": (+1, [(0, 0.9, -0.1, 0.8), (0.3, 1.6, 0.2, 1.5), (1.0, 2.1, 0.9, 2.0)]),
    "THREE_CROWS": (-1, [(0, 0.1, -0.9, -0.8), (-0.3, -0.2, -1.6, -1.5), (-1.0, -0.9, -2.1, -2.0)]),
    "PIN_LOW": (-1, [(0, 0.12, -0.9, 0.1)]),
    "PIN_HIGH": (+1, [(0, 0.9, -0.12, -0.1)]),
}
# casos cercanos que violan UNA condición del patrón
NEG = {
    "ENGULF_BULL": (-1, [(0, 0.05, -0.65, -0.6), (-0.7, 0.1, -0.75, -0.1)]),            # C[t] < O[t-1]
    "ENGULF_BEAR": (+1, [(0, 0.65, -0.05, 0.6), (0.5, 0.75, -0.2, -0.1)]),              # O[t] < C[t-1]
    "HAMMER": (-1, [(0, 0.12, -0.3, 0.1)]),                                            # rng < 0,5 ATR
    "SHOOTING_STAR": (-1, [(0, 0.9, -0.12, -0.1)]),                                    # prev5 < 0
    "MORNING_STAR": (-1, [(0, 0.1, -0.9, -0.8), (-0.9, -0.8, -0.95, -0.85), (-0.85, -0.4, -0.9, -0.5)]),  # C <= punto medio
    "EVENING_STAR": (+1, [(0, 0.9, -0.1, 0.8), (0.9, 0.95, 0.8, 0.85), (0.85, 0.9, 0.35, 0.5)]),
    "THREE_SOLDIERS": (+1, [(0, 0.9, -0.1, 0.8), (0.3, 1.6, 0.2, 1.5), (1.6, 2.1, 1.5, 2.0)]),   # O[t] fuera del cuerpo
    "THREE_CROWS": (-1, [(0, 0.1, -0.9, -0.8), (-0.3, -0.2, -1.6, -1.5), (-1.6, -1.5, -2.1, -2.0)]),
}


@pytest.mark.parametrize("name", list(POS))
def test_pattern_fires(name):
    trend, last = POS[name]
    assert name in _names(_pat(trend, last))


@pytest.mark.parametrize("name", list(NEG))
def test_pattern_does_not_fire_near_miss(name):
    trend, last = NEG[name]
    assert name not in _names(_pat(trend, last))


def test_pin_low_needs_lowest_low_of_20():
    # HAMMER dispara, pero hay un mínimo menor dentro de las 20 velas => no PIN_LOW
    df = _pat(-1, [(0, 0.12, -0.9, 0.1)], spike=(8, "low", 90.0))
    names = _names(df)
    assert "HAMMER" in names and "PIN_LOW" not in names


def test_pin_high_needs_highest_high_of_20_and_ignores_prev5():
    df = _pat(+1, [(0, 0.9, -0.12, -0.1)], spike=(8, "high", 112.0))
    names = _names(df)
    assert "SHOOTING_STAR" in names and "PIN_HIGH" not in names
    # sin tendencia previa (prev5 = 0) PIN_HIGH sí dispara y SHOOTING_STAR no
    names2 = _names(_pat(0, [(0, 0.9, -0.12, -0.1)]))
    assert "PIN_HIGH" in names2 and "SHOOTING_STAR" not in names2
    names3 = _names(_pat(0, [(0, 0.12, -0.9, 0.1)]))
    assert "PIN_LOW" in names3 and "HAMMER" not in names3


def test_output_fields_and_direction():
    trend, last = POS["HAMMER"]
    df = _pat(trend, last)
    out = [p for p in cs.detect_patterns(df) if p["pattern"] == "HAMMER"][0]
    assert out["direction"] == 1 and out["bar_open_time"] == df.index[-1]
    assert out["close"] == df["close"].iloc[-1] and 0.5 < out["atr"] < 1.5


def test_insufficient_history_no_signal():
    trend, last = POS["HAMMER"]
    df = _pat(trend, last)
    assert cs.detect_patterns(df.iloc[-30:]) == []          # 29 previas
    assert "HAMMER" in _names(df.iloc[-31:])                # exactamente 30 previas


# ------------------------------------------------------------------ causalidad

def test_atr_wilder_known_values_and_causal():
    df = _mk([(10, 11, 9, 10)] * 14 + [(10, 13, 10, 12)])
    atr = cs.atr_wilder(df)
    assert atr.iloc[:13].isna().all()
    assert atr.iloc[13] == pytest.approx(2.0)
    tr14 = max(3, abs(13 - 10), abs(10 - 10))
    assert atr.iloc[14] == pytest.approx((2.0 * 13 + tr14) / 14)
    rng = np.random.default_rng(3)
    c = 100 + np.cumsum(rng.normal(0, 1, 80))
    big = _mk([(x, x + 1, x - 1, x + 0.2) for x in c])
    full = cs.atr_wilder(big)
    for n in (30, 50, 79):
        pd.testing.assert_series_equal(cs.atr_wilder(big.iloc[:n]), full.iloc[:n])


def test_detect_does_not_look_ahead():
    trend, last = POS["HAMMER"]
    df = _pat(trend, last)
    n = len(df)
    ref = cs.detect_patterns(df)
    rng = np.random.default_rng(5)
    fut = []
    for i in range(10):
        c = 100 + float(rng.normal(0, 3))
        fut.append((c, c + 5, c - 5, c + 1))
    ext = pd.concat([df, _mk(fut, end_open="2026-12-07 06:45").assign(volume=1.0)])
    assert cs.detect_patterns(ext.iloc[:n]) == ref          # truncar a la misma vela no cambia nada
    mut = ext.copy()
    mut.iloc[n:, mut.columns.get_loc("close")] = 1e6        # datos futuros alterados
    assert cs.detect_patterns(mut.iloc[:n]) == ref


# ------------------------------------------------------------------ resolve

def _fut(bars):
    return _mk([tuple(b) for b in bars]).assign(volume=1.0)


FLAT = (100.0, 100.5, 99.5, 100.0)


def test_resolve_target_long_and_short():
    r = cs.resolve(100.0, 1, 1.0, _fut([FLAT, (100, 101.2, 100.2, 101)]))
    assert (r["outcome"], r["bars"], r["exit_price"]) == (1, 2, 101.0)
    assert r["gross_ret"] == pytest.approx(0.01)
    r = cs.resolve(100.0, -1, 1.0, _fut([FLAT, (100, 99.8, 98.9, 99)]))
    assert (r["outcome"], r["bars"], r["exit_price"]) == (1, 2, 99.0)
    assert r["gross_ret"] == pytest.approx(0.01)


def test_resolve_stop_long_and_short():
    r = cs.resolve(100.0, 1, 1.0, _fut([FLAT, (100, 100.4, 98.9, 99)]))
    assert (r["outcome"], r["bars"]) == (-1, 2) and r["gross_ret"] == pytest.approx(-0.01)
    r = cs.resolve(100.0, -1, 1.0, _fut([(100, 101.1, 99.8, 101)]))
    assert (r["outcome"], r["bars"]) == (-1, 1) and r["gross_ret"] == pytest.approx(-0.01)


def test_resolve_same_bar_counts_stop():
    for d in (1, -1):
        r = cs.resolve(100.0, d, 1.0, _fut([(100, 101.5, 98.5, 100)]))
        assert r["outcome"] == -1 and r["bars"] == 1


def test_resolve_expiry_at_close_of_bar_12_and_ignores_later():
    bars = [FLAT] * 11 + [(100, 100.6, 99.6, 100.4)] + [(100, 110, 90, 100)]
    r = cs.resolve(100.0, 1, 1.0, _fut(bars))
    assert r["outcome"] == 0 and r["bars"] == 12 and r["exit_price"] == 100.4
    assert r["gross_ret"] == pytest.approx(0.004)
    r = cs.resolve(100.0, -1, 1.0, _fut(bars))
    assert r["outcome"] == 0 and r["gross_ret"] == pytest.approx(-0.004)


def test_resolve_pending_when_not_enough_bars():
    r = cs.resolve(100.0, 1, 1.0, _fut([FLAT] * 5))
    assert r["outcome"] is None and r["gross_ret"] is None and r["bars"] == 5


def test_entry_is_open_of_next_bar_and_costs_applied():
    t = pd.Timestamp("2026-12-07 05:00", tz="UTC")
    idx = pd.date_range(t, periods=14, freq="5min")
    rows = [(50.0, 50.2, 49.8, 50.0)] + [(100.0, 100.5, 99.5, 100.0)] * 11 + [(100, 100.6, 99.6, 100.4)] * 2
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).assign(volume=1.0)
    sig = {"symbol": "BTC/USDT", "tf": "5m", "pattern": "HAMMER", "direction": 1, "atr": 1.0, "late": False,
           "bar_open_time": t}
    r = rep.resolve_signal(sig, df)
    assert r["entry"] == 100.0                      # apertura de t+1, no el cierre de t (50)
    assert r["entry_time"] == t + pd.Timedelta(minutes=5)
    assert r["bpct"] == pytest.approx(0.01)
    assert r["outcome"] == 0 and r["gross_ret"] == pytest.approx(0.004)
    assert r["exit_time"] == t + pd.Timedelta(minutes=5) + 12 * pd.Timedelta(minutes=5)
    # costos
    rec = {**sig, **r, "day": "2026-12-07", "p0": 0.4, "ev0_taker": 0.0, "ev0_maker": 0.0}
    m = rep.group_metrics([rec] * 3, 100, t, with_boot=False)
    assert m["ev_taker"] == pytest.approx(0.004 - 0.0020)
    assert m["ev_maker"] == pytest.approx(0.004 - 0.0004)


def test_resolve_signal_pending_without_next_candle():
    t = pd.Timestamp("2026-12-07 05:00", tz="UTC")
    df = pd.DataFrame([(1, 1, 1, 1)], columns=["open", "high", "low", "close"],
                      index=pd.DatetimeIndex([t])).assign(volume=1.0)
    sig = {"symbol": "X", "tf": "5m", "pattern": "HAMMER", "direction": 1, "atr": 1.0, "late": False,
           "bar_open_time": t}
    assert rep.resolve_signal(sig, df)["outcome"] is None


# ------------------------------------------------------------------ estadística

def test_benjamini_hochberg_known_example():
    p = [0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216]
    assert rep.benjamini_hochberg(p, 0.05) == [True, True] + [False] * 8
    # orden de entrada no importa; step-up rescata p que supera su propio umbral
    p2 = [0.04, 0.001, 0.02, 0.5]          # umbrales 0.0125,0.025,0.0375,0.05 -> k=2 (0.001,0.02<=0.025)
    assert rep.benjamini_hochberg(p2, 0.05) == [False, True, True, False]
    assert rep.benjamini_hochberg([0.2, 0.3], 0.05) == [False, False]


def test_wilson_known_value():
    lo, hi = rep.wilson(50, 100)
    assert lo == pytest.approx(0.4038, abs=1e-3) and hi == pytest.approx(0.5962, abs=1e-3)


def test_bootstrap_deterministic_and_directional():
    days = np.repeat(np.arange(20), 10)
    pos = np.full(200, 0.2) + np.random.default_rng(1).normal(0, 0.05, 200)
    assert rep.boot_delta_p(days, pos) == rep.boot_delta_p(days, pos)
    assert rep.boot_delta_p(days, pos) < 0.001
    assert rep.boot_delta_p(days, -pos) > 0.99
    lo, hi = rep.boot_mean_ci(days, pos)
    assert 0.15 < lo < hi < 0.25


# ------------------------------------------------------------------ sandbox

def _srec(sym, tf, entry, bars, gross, outcome=1, late=False, pattern="HAMMER"):
    et = pd.Timestamp(entry, tz="UTC")
    return {"symbol": sym, "tf": tf, "pattern": pattern, "late": late, "entry_time": et, "outcome": outcome,
            "gross_ret": gross, "exit_time": (et + bars * pd.Timedelta(minutes=5)) if outcome is not None else None}


def test_sandbox_one_open_per_symbol_tf_and_notional():
    recs = [
        _srec("BTC/USDT", "5m", "2026-12-07 05:00", 4, 0.01),
        _srec("BTC/USDT", "5m", "2026-12-07 05:10", 3, 0.01, pattern="PIN_LOW"),   # abierta la primera: no opera
        _srec("BTC/USDT", "15m", "2026-12-07 05:10", 3, -0.005),                  # otro marco: opera
        _srec("ETH/USDT", "5m", "2026-12-07 05:10", 3, 0.0),                      # otro símbolo: opera
        _srec("BTC/USDT", "5m", "2026-12-07 05:20", 3, 0.01),                     # primera cerró 05:20: opera
        _srec("SOL/USDT", "5m", "2026-12-07 05:00", 1, 0.05, late=True),          # tardía: fuera
    ]
    s = rep.sandbox(recs)
    assert s["trades"] == 4 and s["skipped_open_same_key"] == 1
    expect = 100 + 10 * (0.01 - 0.002) + 10 * (-0.005 - 0.002) + 10 * (0.0 - 0.002) + 10 * (0.01 - 0.002)
    assert s["final_equity"] == pytest.approx(expect)


def test_sandbox_notional_capped_by_equity():
    s = rep.sandbox([_srec("BTC/USDT", "5m", "2026-12-07 05:00", 1, 0.10)], capital=5.0)
    assert s["final_equity"] == pytest.approx(5.0 + 5.0 * (0.10 - 0.002))
    s = rep.sandbox([_srec("BTC/USDT", "5m", "2026-12-07 05:00", 1, 0.10)], capital=0.0)
    assert s["trades"] == 0 and s["skipped_no_equity"] == 1


def test_sandbox_unresolved_blocks_key():
    recs = [_srec("BTC/USDT", "5m", "2026-12-07 05:00", 0, 0.0, outcome=None),
            _srec("BTC/USDT", "5m", "2026-12-07 06:00", 2, 0.01)]
    s = rep.sandbox(recs)
    assert s["trades"] == 1 and s["open"] == 1 and s["skipped_open_same_key"] == 1 and s["final_equity"] == 100.0


# ------------------------------------------------------------------ informe end-to-end (offline)

def _random_candles(seed, n=400, tf="5m", end="2026-12-07 06:00"):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n)))
    o = np.concatenate([[100.0], c[:-1]])
    hi = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.001, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.001, n)))
    idx = pd.date_range(end=pd.Timestamp(end, tz="UTC"), periods=n, freq=tf.replace("m", "min"))
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c, "volume": 1.0}, index=idx)


def test_build_report_runs_and_is_deterministic():
    df = _random_candles(1)
    start = df.index[100]
    sigs = []
    for k, t in enumerate(df.index[110:300:7]):
        i = df.index.get_loc(t)
        atr = float(cs.atr_wilder(df).iloc[i])
        sigs.append({"symbol": "BTC/USDT", "tf": "5m", "pattern": cs.PATTERNS[k % 10],
                     "direction": 1 if k % 2 else -1, "atr": atr, "late": k % 11 == 0, "bar_open_time": t})
    end = df.index[-1] + pd.Timedelta(minutes=5)
    a = rep.build_report(sigs, {("BTC/USDT", "5m"): df}, start, end)
    b = rep.build_report(sigs, {("BTC/USDT", "5m"): df}, start, end)
    assert a == b
    assert a["tests"] == 20 and len(a["results"]) == 20
    assert a["signals_late"] == sum(s["late"] for s in sigs)
    assert a["base_candles"]["5m"] > 200
    assert a["sandbox"]["trades"] > 0
    assert "E12" in rep.format_table(a)
    done = [x for x in a["results"] if x["metrics"]["n"]]
    assert done and all(x["status"] == "no concluyente" for x in done)     # n < 200
    for x in done:
        m = x["metrics"]
        assert 0 <= m["wilson_lo"] <= m["precision"] <= m["wilson_hi"] <= 1
        assert math.isclose(m["delta"], m["precision"] - m["p0"])


def test_parse_signals_filters_non_e12_rows():
    rows = [
        {"strategy_name": "e12_candle_hammer_5m", "symbol": "BTC/USDT", "action": "BUY",
         "metadata": {"pattern": "HAMMER", "tf": "5m", "bar_open_time": "2026-12-07T05:55:00+00:00",
                      "atr": 1.5, "late": False}},
        {"strategy_name": "e10_down_continuation", "symbol": "BTC/USDT", "action": "SELL", "metadata": {}},
    ]
    out = rep.parse_signals(rows)
    assert len(out) == 1 and out[0]["direction"] == 1 and out[0]["atr"] == 1.5


# ------------------------------------------------------------------ registrador (fakes, sin red)

class FakeDB:
    def __init__(self):
        self.rows = []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        out = [r for r in self.rows if all(r.get(k) == v for k, v in (filters or {}).items())]
        return list(reversed(out))[:limit] if limit else out

    async def insert(self, table, data):
        assert table == "strategy_signals"
        self.rows.append(dict(data))
        return data


class FakeMarket:
    def __init__(self, frames, fail=()):
        self.frames, self.fail, self.closed, self.calls = frames, set(fail), False, []

    async def fetch_ohlcv(self, symbol, timeframe, limit=500):
        self.calls.append((symbol, timeframe, limit))
        if symbol in self.fail:
            raise RuntimeError("boom")
        df = self.frames.get((symbol, timeframe))
        if df is None:
            return []
        return [{"symbol": symbol, "timeframe": timeframe, "ts": ts.strftime("%Y-%m-%dT%H:%M:%S") + "Z",
                 "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume}
                for ts, r in df.iterrows()]

    async def close(self):
        self.closed = True


def _with_running(df):
    """Agrega la vela en curso (abre 06:00, now = 06:00:40) con un patrón 'falso' que no debe verse."""
    last = df["close"].iloc[-1]
    run = _mk([(last, last + 9, last - 9, last)], end_open="2026-12-07 06:00")
    return pd.concat([df, run])


def test_closed_only_drops_in_progress_candle():
    df = _with_running(_pat(*POS["HAMMER"]))
    assert df.index[-1] == pd.Timestamp("2026-12-07 06:00", tz="UTC")
    out = cs.closed_only(df, "5m", NOW)
    assert out.index[-1] == pd.Timestamp("2026-12-07 05:55", tz="UTC") and len(out) == len(df) - 1
    # al instante exacto del cierre la vela ya cuenta como cerrada
    assert len(cs.closed_only(df, "5m", datetime(2026, 12, 7, 6, 5, tzinfo=timezone.utc))) == len(df)


def test_record_signals_first_run_idempotent_and_fields(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(cs, "START_FILE", tmp_path / "e12_shadow_start.json")
    df = _with_running(_pat(*POS["HAMMER"]))
    market = FakeMarket({("BTC/USDT", "5m"): df}, fail={"ETH/USDT"})
    db = FakeDB()
    n1 = asyncio.run(cs.record_signals(NOW, market=market, db=db))
    assert n1 >= 2 and (tmp_path / "e12_shadow_start.json").exists()
    names = {r["strategy_name"] for r in db.rows}
    assert "e12_candle_hammer_5m" in names and "e12_candle_pin_low_5m" in names
    h = [r for r in db.rows if r["strategy_name"] == "e12_candle_hammer_5m"][0]
    assert h["pool"] == "research" and h["action"] == "BUY" and h["confidence"] == 0 and h["symbol"] == "BTC/USDT"
    md = h["metadata"]
    assert md["shadow"] is True and md["pattern"] == "HAMMER" and md["tf"] == "5m"
    assert md["bar_open_time"] == "2026-12-07T05:55:00+00:00"          # la vela en curso (06:00) se descartó
    assert md["late"] is False and md["prereg"].endswith("prereg-e12-velas-shadow-20261207.md")
    assert h["entry_price"] == pytest.approx(df["close"].iloc[-2])
    assert h["target_price"] == pytest.approx(h["entry_price"] + md["atr"])
    assert h["stop_price"] == pytest.approx(h["entry_price"] - md["atr"])
    # idempotencia: segunda corrida con los mismos datos no duplica
    n2 = asyncio.run(cs.record_signals(NOW, market=market, db=db))
    assert n2 == 0 and len(db.rows) == n1
    assert len({c[0] for c in market.calls}) == 14      # ETH falló y no cortó los demás


def test_record_signals_closes_own_market_client(tmp_path, monkeypatch):
    import asyncio
    import src.data.market_crypto as mc
    monkeypatch.setattr(cs, "START_FILE", tmp_path / "start.json")
    made = []
    monkeypatch.setattr(mc, "CryptoMarketData", lambda: made.append(FakeMarket({})) or made[-1])
    asyncio.run(cs.record_signals(NOW, db=FakeDB()))
    assert len(made) == 1 and made[0].closed


def test_record_signals_first_run_only_last_bar_then_catch_up(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(cs, "START_FILE", tmp_path / "start.json")
    base = _pat(*POS["HAMMER"])
    plain = _mk([(base["close"].iloc[-1],) * 4], end_open="2026-12-07 06:00")
    df = pd.concat([base, plain, _mk([(base["close"].iloc[-1],) * 4], end_open="2026-12-07 06:05")])
    now = datetime(2026, 12, 7, 6, 10, 40, tzinfo=timezone.utc)
    market = FakeMarket({("BTC/USDT", "5m"): df})
    db = FakeDB()
    assert asyncio.run(cs.record_signals(now, market=market, db=db)) == 0     # 1.ª corrida: solo la última vela
    n = asyncio.run(cs.record_signals(now, market=market, db=db))              # catch-up de 3 anteriores
    assert n >= 1
    assert all(r["metadata"]["late"] is True for r in db.rows)
    assert asyncio.run(cs.record_signals(now, market=market, db=db)) == 0


def test_catch_up_is_causal(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(cs, "START_FILE", tmp_path / "start.json")
    (tmp_path / "start.json").write_text("{}")
    df = _random_candles(7, n=120, end="2026-12-07 05:55")
    seen = []
    monkeypatch.setattr(cs, "detect_patterns", lambda sub: seen.append((len(sub), sub.index[-1])) or [])
    asyncio.run(cs.record_signals(NOW, market=FakeMarket({("BTC/USDT", "5m"): df}), db=FakeDB()))
    lens = [s for s in seen]
    assert [n for n, _ in lens] == [len(df) - k for k in range(4)]
    assert all(t == df.index[n - 1] for n, t in lens)                 # sub-DataFrame termina en la vela evaluada

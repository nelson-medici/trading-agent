"""ORB: ventana de apertura en hora de Nueva York (con DST automático) y modo UTC legado."""
import numpy as np
import pandas as pd
import pytest

from src.strategies.orb import ORBIntradayStrategy

NY_PARAMS = {
    "session_tz": "America/New_York", "range_start": "09:30", "range_minutes": 30,
    "max_entry": "12:00", "min_range_candles": 5, "min_volume_ratio": 1.3, "target_multiplier": 2.5, "stop_buffer_atr": 0.3,
}


def _day(date: str, breakout_at: str | None, n_hist_days: int = 2, vol_mult: float = 2.0) -> pd.DataFrame:
    """Velas de 5m de varias sesiones NY. El día `date` tiene un rango 100–101 entre 09:30 y 10:00 y,
    si se pide, una vela que rompe 101 a la hora `breakout_at` (hora NY). Termina en esa vela."""
    rows = []
    tz = "America/New_York"
    days = pd.bdate_range(end=date, periods=n_hist_days + 1)
    rng = np.random.default_rng(0)
    for d in days:
        is_target = d.strftime("%Y-%m-%d") == date
        start = pd.Timestamp(f"{d:%Y-%m-%d} 09:30", tz=tz)
        end = pd.Timestamp(f"{d:%Y-%m-%d} {breakout_at}", tz=tz) if (is_target and breakout_at) else pd.Timestamp(f"{d:%Y-%m-%d} 16:00", tz=tz)
        t = start
        while t <= end:
            base = 100.5 + rng.normal(0, 0.1)
            o, c = base, base + rng.normal(0, 0.05)
            h, l = max(o, c) + 0.2, min(o, c) - 0.2
            v = 1000.0
            if is_target and t < start + pd.Timedelta(minutes=30):
                h, l = 101.0, 100.0  # rango de apertura exacto
            if is_target and breakout_at and t == end:
                o, c, h, l, v = 100.9, 101.1, 101.15, 100.85, 1000.0 * vol_mult
            rows.append({"ts": t.tz_convert("UTC"), "open": o, "high": h, "low": l, "close": c, "volume": v})
            t += pd.Timedelta(minutes=5)
    return pd.DataFrame(rows)


def test_breakout_after_range_in_standard_time():
    # Diciembre: NY = UTC-5 → 09:30 NY = 14:30 UTC
    df = _day("2026-12-03", breakout_at="10:05")
    sig = ORBIntradayStrategy(NY_PARAMS).evaluate(df, "SPY")
    assert sig.action == "BUY", sig.reasoning
    assert sig.metadata["range_high"] == 101.0 and sig.metadata["range_low"] == 100.0
    assert sig.metadata["range_start"].startswith("2026-12-03T14:30:00+00:00")
    assert sig.metadata["range_end"].startswith("2026-12-03T15:00:00+00:00")


def test_breakout_in_daylight_time_shifts_window():
    # Junio: NY = UTC-4 → 09:30 NY = 13:30 UTC
    df = _day("2026-06-10", breakout_at="10:05")
    sig = ORBIntradayStrategy(NY_PARAMS).evaluate(df, "SPY")
    assert sig.action == "BUY", sig.reasoning
    assert sig.metadata["range_start"].startswith("2026-06-10T13:30:00+00:00")


def test_no_signal_while_still_inside_range():
    df = _day("2026-12-03", breakout_at="09:50")
    sig = ORBIntradayStrategy(NY_PARAMS).evaluate(df, "SPY")
    assert sig.action == "NONE" and "dentro de opening range" in sig.reasoning


def test_no_signal_after_max_entry():
    df = _day("2026-12-03", breakout_at="12:05")
    sig = ORBIntradayStrategy(NY_PARAMS).evaluate(df, "SPY")
    assert sig.action == "NONE" and "fuera de ventana" in sig.reasoning


def test_low_volume_breakout_rejected():
    df = _day("2026-12-03", breakout_at="10:05", vol_mult=1.0)
    sig = ORBIntradayStrategy(NY_PARAMS).evaluate(df, "SPY")
    assert sig.action == "NONE" and "volumen" in sig.reasoning


def test_hourly_candles_cannot_form_range():
    """Con velas de 1h el rango de 30 min tiene a lo sumo una vela: no debe operar (era el bug en producción)."""
    df = _day("2026-12-03", breakout_at="10:05")
    hourly = df.iloc[::12].copy()  # una de cada 12 velas de 5m ≈ 1h
    sig = ORBIntradayStrategy(NY_PARAMS).evaluate(pd.concat([hourly] * 5, ignore_index=True), "SPY")
    assert sig.action == "NONE"


def test_legacy_utc_mode_still_works():
    s = ORBIntradayStrategy({"range_start_utc_hour": 12, "range_duration_hours": 4, "max_entry_hour_utc": 22})
    rs, re_, me = s._session_window(pd.Timestamp("2026-12-03 17:00", tz="UTC"))
    assert (rs.hour, re_.hour, me.hour) == (12, 16, 22)

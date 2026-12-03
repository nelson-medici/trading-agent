from datetime import datetime, timezone

import numpy as np
import pandas as pd

from src.research import ema_shadow as es


def _series(vals, start="2026-01-01"):
    return pd.Series(vals, index=pd.date_range(start, periods=len(vals), freq="D"))


def test_db_symbol_mapping():
    assert es.db_symbol("BTC-USD") == "BTC/USDT"
    assert es.db_symbol("DOGE-USD") == "DOGE/USDT"
    assert es.db_symbol("SPY") == "SPY"


def test_cross_detection_up_then_down():
    # baja larga, sube fuerte, vuelve a bajar: un cruce al alza y uno a la baja
    c = _series(list(np.linspace(100, 60, 80)) + list(np.linspace(60, 140, 60)) + list(np.linspace(140, 50, 80)))
    st = es.ema_state(c)
    assert st["cross_up"].sum() == 1 and st["cross_dn"].sum() == 1
    assert st.index[st["cross_up"]][0] < st.index[st["cross_dn"]][0]


def test_state_is_causal():
    rng = np.random.default_rng(3)
    c = _series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 400))))
    full, cut = es.ema_state(c), es.ema_state(c.iloc[:300])
    assert bool(full["bull"].iloc[299]) == bool(cut["bull"].iloc[299])
    assert bool(full["cross_up"].iloc[299]) == bool(cut["cross_up"].iloc[299])


def test_pending_signals_late_flag():
    c = _series(list(np.linspace(100, 60, 80)) + list(np.linspace(60, 140, 60)))
    st = es.ema_state(c)
    up_day = st.index[st["cross_up"]][0]
    bar_close = datetime(up_day.year, up_day.month, up_day.day, tzinfo=timezone.utc) + pd.Timedelta(days=1)
    on_time = es.pending_signals(st.loc[:up_day], bar_close + pd.Timedelta(hours=1), 1)
    assert len(on_time) == 1 and on_time[0]["action"] == "BUY" and on_time[0]["late"] is False
    late = es.pending_signals(st.loc[:up_day], bar_close + pd.Timedelta(hours=30), 1)
    assert late[0]["late"] is True


def test_no_signal_without_cross():
    c = _series(np.linspace(100, 200, 120))
    st = es.ema_state(c)
    assert es.pending_signals(st.tail(10), datetime.now(timezone.utc), 5) == []

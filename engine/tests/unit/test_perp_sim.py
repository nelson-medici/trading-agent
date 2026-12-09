"""Perp simulado (USDⓈ-M): módulo puro, scalper venue=perp, lab net_perp_* y Savings. Sin red ni DB."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.execution import perp_sim as ps
from src.portfolio.savings import plan_transfers
from src.scalper import lab, session
from src.scalper.indicators import merged_params

U = timezone.utc
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=U)


# ---------- módulo puro ----------
def test_fee_and_constants():
    assert ps.fee(1000) == pytest.approx(0.5)
    assert ps.fee(1000, "maker") == pytest.approx(0.2)
    assert ps.MAX_LEVERAGE == 3 and ps.DEFAULT_SLIPPAGE == 0.0002
    with pytest.raises(ValueError):
        ps.fee(1, "x")


def test_funding_signs():
    assert ps.funding_payment("LONG", 1000, 0.0001) == pytest.approx(0.1)     # largo paga
    assert ps.funding_payment("SHORT", 1000, 0.0001) == pytest.approx(-0.1)   # corto cobra
    assert ps.funding_payment("LONG", 1000, -0.0001) == pytest.approx(-0.1)   # rate<0: largo cobra
    assert ps.funding_payment("SHORT", 1000, -0.0001) == pytest.approx(0.1)


def test_funding_events_exact_edges():
    d = datetime(2026, 12, 1, tzinfo=U)
    h8 = d + timedelta(hours=8)
    assert ps.funding_events_between(h8, h8 + timedelta(hours=1)) == []                   # apertura == evento: no cuenta
    assert ps.funding_events_between(h8 - timedelta(seconds=1), h8) == [h8]               # cierre == evento: cuenta
    assert ps.funding_events_between(h8 - timedelta(hours=1), h8 - timedelta(seconds=1)) == []
    assert ps.funding_events_between(d + timedelta(hours=1), d + timedelta(hours=25)) == [
        h8, d + timedelta(hours=16), d + timedelta(days=1)]
    assert ps.funding_events_between(h8, h8) == []
    assert ps.funding_events_between(h8 + timedelta(hours=1), h8) == []


@pytest.mark.parametrize("lev", [1, 2, 3])
def test_liquidation_long_short(lev):
    assert ps.liquidation_price("LONG", 100, lev) == pytest.approx(100 * (1 - 1 / lev + 0.004))
    assert ps.liquidation_price("SHORT", 100, lev) == pytest.approx(100 * (1 + 1 / lev - 0.004))
    assert ps.liquidation_price("LONG", 100, lev) < 100 < ps.liquidation_price("SHORT", 100, lev)


def test_liquidation_3x_values():
    assert ps.liquidation_price("LONG", 100, 3) == pytest.approx(67.0667, abs=1e-3)
    assert ps.liquidation_price("SHORT", 100, 3) == pytest.approx(132.9333, abs=1e-3)


@pytest.mark.parametrize("bad", [3.01, 4, 10, 0.5, 0])
def test_leverage_over_max_raises(bad):
    with pytest.raises(ValueError):
        ps.liquidation_price("LONG", 100, bad)
    with pytest.raises(ValueError):
        ps.validate_leverage(bad)


def test_short_winner_net_of_fees():
    size, entry, exit_ = 2.0, 100.0, 98.0
    fees = ps.fee(size * entry) + ps.fee(size * exit_)
    assert ps.pnl("SHORT", entry, exit_, size, fees) == pytest.approx(4.0 - 0.1 - 0.098)
    assert ps.pnl("LONG", entry, exit_, size, fees) == pytest.approx(-4.0 - 0.198)
    # el corto cobra funding positivo: funding negativo (cobra) suma
    assert ps.pnl("SHORT", entry, exit_, size, fees, funding=-0.2) == pytest.approx(4.0 - 0.198 + 0.2)


# ---------- scalper ----------
class Store:
    def __init__(self):
        self.updates, self.ledger = [], []

    async def update_trade(self, tid, upd):
        self.updates.append(upd)

    async def insert_ledger_trade(self, row):
        self.ledger.append(row)
        return {"id": "L1"}


def _st():
    return {"realized_pnl_usd": 0.0, "peak_pnl_usd": 0.0, "wins": 0, "losses": 0, "consecutive_losses": 0}


def _trade(entry, stop, target, opened):
    return {"id": "t1", "symbol": "BTC/USDT", "entry_price": entry, "initial_stop": stop, "stop_price": stop,
            "target_price": target, "high_water": entry, "last_price": entry, "breakeven_moved": False,
            "opened_at": opened.isoformat(), "size_units": 2.0}


def _p(**kw):
    p = merged_params({})
    p.update({"time_stop_min": 999, "trail_at_r": 99.0, "breakeven_at_r": 99.0})
    p.update(kw)
    return p


def _df(t0, rows):
    return pd.DataFrame([{"ts": pd.Timestamp(t0 + timedelta(minutes=i)), "open": o, "high": h, "low": l,
                          "close": c, "volume": 1.0} for i, (o, h, l, c) in enumerate(rows)])


@pytest.fixture(autouse=True)
def no_db(monkeypatch):
    import src.learning.trade_analyzer as ta
    import src.learning.postmortem as pm

    async def _noop(*a, **k):
        return None
    monkeypatch.setattr(ta, "analyze_trade", _noop)
    monkeypatch.setattr(pm, "run_postmortem", _noop)
    import src.core.db as db
    monkeypatch.setattr(db, "get_db", lambda: None)


@pytest.mark.asyncio
async def test_default_is_spot_unchanged():
    p = merged_params({})
    assert p["venue"] == "spot" and p["leverage"] == 1
    store = Store()
    await session._close_trade(store, {}, _trade(100, 101, 97, T0), 98.0, "target", _st(), p, T0 + timedelta(hours=1), is_short=True)
    assert store.ledger[0]["commission_usd"] == pytest.approx(0.001 * 2 * (100 + 98))
    assert store.ledger[0]["pnl_usd"] == pytest.approx(4.0 - 0.396)


@pytest.mark.asyncio
async def test_perp_short_winner_fees_and_funding(monkeypatch):
    async def rate(sym):
        return 0.0001
    monkeypatch.setattr(session, "_funding_rate_now", rate)
    store, p = Store(), _p(venue="perp", leverage=2)
    opened = datetime(2026, 12, 1, 7, 30, tzinfo=U)
    now = datetime(2026, 12, 1, 17, 0, tzinfo=U)  # cruza 08:00 y 16:00
    await session._close_trade(store, {}, _trade(100, 101, 97, opened), 98.0, "target", _st(), p, now, is_short=True)
    row = store.ledger[0]
    comm = 0.0007 * 2 * (100 + 98)
    assert row["commission_usd"] == pytest.approx(comm) and row["side"] == "SHORT"
    funding = 2 * (-1) * 2 * 98 * 0.0001  # corto cobra 2 eventos
    assert row["pnl_usd"] == pytest.approx(4.0 - comm - funding) and row["pnl_usd"] > 0


@pytest.mark.asyncio
async def test_perp_long_pays_funding(monkeypatch):
    async def rate(sym):
        return 0.0002
    monkeypatch.setattr(session, "_funding_rate_now", rate)
    store, p = Store(), _p(venue="perp")
    opened = datetime(2026, 12, 1, 7, 30, tzinfo=U)
    await session._close_trade(store, {}, _trade(100, 99, 103, opened), 102.0, "target", _st(), p,
                               datetime(2026, 12, 1, 9, 0, tzinfo=U))
    assert store.ledger[0]["pnl_usd"] == pytest.approx(4.0 - 0.0007 * 2 * 202 - 2 * 102 * 0.0002)


@pytest.mark.asyncio
async def test_perp_no_funding_event_no_rate_fetch(monkeypatch):
    async def boom(sym):
        raise AssertionError("no debe pedir funding sin eventos")
    monkeypatch.setattr(session, "_funding_rate_now", boom)
    store = Store()
    await session._close_trade(store, {}, _trade(100, 99, 103, T0), 102.0, "target", _st(), _p(venue="perp"), T0 + timedelta(hours=1))
    assert len(store.ledger) == 1


@pytest.fixture
def closes(monkeypatch):
    calls = []

    async def fake_close(store, sess, trade, exit_price, reason, st, p, now, is_short=False):
        calls.append((reason, exit_price, is_short))
    monkeypatch.setattr(session, "_close_trade", fake_close)
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("lev", [1, 2, 3])
async def test_liquidation_long(closes, lev):
    p = _p(venue="perp", leverage=lev)
    liq = ps.liquidation_price("LONG", 100.0, lev)
    tr = _trade(100.0, liq - 1.0, 200.0, T0 - timedelta(seconds=30))   # stop más allá de la liquidación
    df = _df(T0, [(100, 100.1, liq - 0.5, liq - 0.2)])
    await session._manage_trade(Store(), {}, tr, df, liq - 0.2, p, {}, T0 + timedelta(seconds=50))
    assert closes == [("liquidation", pytest.approx(liq), False)]


@pytest.mark.asyncio
@pytest.mark.parametrize("lev", [1, 2, 3])
async def test_liquidation_short(closes, lev):
    p = _p(venue="perp", leverage=lev)
    liq = ps.liquidation_price("SHORT", 100.0, lev)
    tr = _trade(100.0, liq + 1.0, 1.0, T0 - timedelta(seconds=30))
    df = _df(T0, [(100, liq + 0.5, 99.9, liq + 0.2)])
    await session._manage_trade(Store(), {}, tr, df, liq + 0.2, p, {}, T0 + timedelta(seconds=50))
    assert closes == [("liquidation", pytest.approx(liq), True)]


@pytest.mark.asyncio
async def test_stop_before_liquidation_is_plain_stop(closes):
    p = _p(venue="perp", leverage=3)
    tr = _trade(100.0, 99.0, 103.0, T0 - timedelta(seconds=30))
    df = _df(T0, [(100, 100.1, 98.9, 99.0)])
    await session._manage_trade(Store(), {}, tr, df, 98.95, p, {}, T0 + timedelta(seconds=50))
    assert closes[0][0] == "stop"


@pytest.mark.asyncio
async def test_spot_never_liquidates(closes):
    p = _p()
    tr = _trade(100.0, 40.0, 200.0, T0 - timedelta(seconds=30))
    df = _df(T0, [(100, 100.1, 60.0, 61.0)])
    await session._manage_trade(Store(), {}, tr, df, 61.0, p, {}, T0 + timedelta(seconds=50))
    assert closes == []


def test_breakeven_uses_perp_cost():
    assert session._side_cost_pct(merged_params({})) == 0.001
    assert session._side_cost_pct(merged_params({"venue": "perp"})) == pytest.approx(0.0007)
    assert session._side_cost_pct(merged_params({"venue": "perp", "perp_slippage_per_side": 0.0})) == pytest.approx(0.0005)


@pytest.mark.asyncio
async def test_breakeven_stop_level_perp(closes):
    p = _p(venue="perp", leverage=1, breakeven_at_r=1.0)
    tr = _trade(100.0, 99.0, 110.0, T0 - timedelta(seconds=30))
    df = _df(T0, [(100, 101.2, 99.9, 101.0)])
    out = await session._manage_trade(Store(), {}, tr, df, 101.0, p, {}, T0 + timedelta(seconds=50))
    assert out["stop_price"] == pytest.approx(100 * (1 + 2 * 0.0007))


# ---------- lab ----------
def test_lab_net_perp():
    from tests.unit.test_scalper_lab import outcome
    o = outcome(1, 100, 99, 102, [(100, 100.5, 99.8, 100.2), (100.2, 102.2, 100.1, 102)])
    assert o["net_perp_taker"] == pytest.approx(0.02 - 0.0014)
    assert o["net_perp_maker"] == pytest.approx(0.02 - 0.0004)
    assert o["net_taker"] == pytest.approx(0.02 - 0.0020) and o["net_maker"] == pytest.approx(0.02 - 0.0004)


# ---------- Savings ----------
@pytest.mark.parametrize("short", [False, True])
@pytest.mark.asyncio
async def test_perp_winner_enters_savings_40pct(monkeypatch, short):
    async def rate(sym):
        return 0.0
    monkeypatch.setattr(session, "_funding_rate_now", rate)
    store, p = Store(), _p(venue="perp", leverage=3, capital_pool="tactical")
    tr = _trade(100, 101, 97, T0) if short else _trade(100, 99, 103, T0)
    await session._close_trade(store, {}, tr, 98.0 if short else 102.0, "target", _st(), p, T0 + timedelta(hours=1), is_short=short)
    row = {**store.ledger[0], "id": "L1", "exit_at": store.ledger[0]["exit_at"]}
    assert row["pnl_usd"] > 0 and row["pool"] == "tactical"
    plan = plan_transfers([row], [], {"tactical": 100})
    assert len(plan) == 1
    wd, dp = plan[0]
    assert wd["amount_usd"] == pytest.approx(row["pnl_usd"] * 0.4, abs=1e-6)
    assert dp["pool"] == "savings" and dp["event_type"] == "deposit"


def test_lab_params_version_unchanged_in_spot():
    """En spot, las claves del modo perp no deben cambiar la huella del laboratorio (serie continua)."""
    from src.scalper import lab
    p = lab.lab_params({})
    legacy = {k: v for k, v in p.items() if k not in ("venue", "leverage", "perp_slippage_per_side")}
    assert lab.params_version(p) == lab.params_version(legacy)
    perp = dict(p, venue="perp", leverage=2)
    assert lab.params_version(perp) != lab.params_version(p)

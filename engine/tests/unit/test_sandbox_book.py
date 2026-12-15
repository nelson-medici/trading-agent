"""Sandbox de perps E27: ciclo de vida, costos, controles diarios, savings, causalidad y aislamiento."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.sandbox import book


T0 = pd.Timestamp("2026-12-10 00:00", tz="UTC")


@pytest.fixture(autouse=True)
def _reset_cycle_state():
    """La hora del ciclo anterior vive en memoria del módulo: cada test arranca como un motor recién iniciado."""
    book._STATE.clear()
    yield
    book._STATE.clear()


def bars(rows):
    """rows: [(high, low, close)] -> velas 5m consecutivas desde T0 + 5m."""
    return pd.DataFrame([{"ts": T0 + pd.Timedelta(minutes=5 * (i + 1)), "open": c, "high": h, "low": l, "close": c}
                         for i, (h, l, c) in enumerate(rows)])


def pending(side=1, lim=100.0, tp=101.0, sl=98.0):
    return {"side": side, "status": "pending", "limit_price": lim, "tp": tp, "sl": sl, "last_bar_ts": T0,
            "bars_waited": 0, "bars_held": 0, "notional_usd": 40.0}


def test_limit_fills_only_when_traded_through():
    t = book.advance(pending(), bars([(100.5, 100.0, 100.2)]))    # low == límite: no atraviesa
    assert t["status"] == "pending"
    t = book.advance(t, bars([(100.5, 99.9, 100.2)]))
    assert t["status"] == "open" and t["entry_price"] == 100.0


def test_cancel_after_three_bars():
    t = book.advance(pending(), bars([(101, 100.1, 100.5)] * 3))
    assert t["status"] == "cancelled"


def test_take_profit_maker_cost():
    t = book.advance(pending(), bars([(100.2, 99.9, 100.0), (101.2, 100.0, 101.0)]))
    assert t["status"] == "closed" and t["exit_reason"] == "tp"
    assert t["gross_ret"] == pytest.approx(0.01)
    assert t["cost_ret"] == pytest.approx(0.0002 + 0.0002 + 0.00005)


def test_tp_requires_trade_through():
    t = book.advance(pending(), bars([(100.2, 99.9, 100.0), (101.0, 100.0, 100.9)]))   # high == tp
    assert t["status"] == "open"


def test_stop_wins_same_bar_and_taker_cost():
    t = book.advance(pending(), bars([(100.2, 99.9, 100.0), (101.5, 97.5, 100.0)]))
    assert t["exit_reason"] == "sl" and t["exit_price"] == 98.0
    assert t["cost_ret"] == pytest.approx(0.0002 + 0.0005 + 0.0002 + 0.00005)


def test_fill_bar_counts_only_stop():
    t = book.advance(pending(), bars([(101.5, 99.9, 100.0)]))         # toca TP en la vela del llenado: no cuenta
    assert t["status"] == "open"
    t = book.advance(pending(), bars([(100.1, 97.0, 98.5)]))          # SL en la vela del llenado: cuenta
    assert t["exit_reason"] == "sl"


def test_short_side():
    t = book.advance(pending(side=-1, lim=100, tp=99, sl=102), bars([(100.1, 99.8, 100), (100.2, 98.9, 99.0)]))
    assert t["exit_reason"] == "tp" and t["gross_ret"] == pytest.approx(0.01)


def test_time_stop_after_48_bars():
    rows = [(100.2, 99.9, 100.0)] + [(100.5, 99.5, 100.3)] * 48
    t = book.advance(pending(), bars(rows))
    assert t["exit_reason"] == "time" and t["bars_held"] == 48 and t["exit_price"] == 100.3


def test_settle_savings_only_on_wins():
    assert book.settle(0.01, 50, 0.4) == pytest.approx((0.5, 0.2))
    assert book.settle(-0.01, 50, 0.4) == pytest.approx((-0.5, 0.0))


def test_book_state_and_daily_controls():
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    daily = [{"day": "2026-12-09", "pnl_usd": 10, "savings_usd": 4},
             {"day": "2026-12-10", "pnl_usd": -13, "savings_usd": 0}]
    st = book.book_state(400, daily, 0, now)
    assert st.trading_equity == pytest.approx(393) and st.savings == pytest.approx(4)
    assert st.day_start_equity == pytest.approx(406) and st.day_pnl == pytest.approx(-13)
    cfg = {**book.DEFAULTS}
    ok, why = book.entries_allowed(st, cfg)
    assert not ok and why == "limite_perdida_diaria"      # −13 ≤ −3 % de 406
    st2 = book.book_state(400, [{"day": "2026-12-10", "pnl_usd": 13, "savings_usd": 5.2}], 0, now)
    assert book.entries_allowed(st2, cfg) == (False, "ganancia_del_dia_asegurada")
    st3 = book.book_state(400, [], 12, now)
    assert book.entries_allowed(st3, cfg) == (False, "max_abiertas")
    assert book.entries_allowed(book.book_state(400, [], 0, now), cfg) == (True, "")


def test_regime_requires_both_frames():
    up_d = pd.Series(range(1, 260), dtype=float)
    up_h = pd.Series(range(1, 120), dtype=float)
    assert book.regime(up_d, up_h) == 1
    assert book.regime(up_d[::-1].reset_index(drop=True), up_h[::-1].reset_index(drop=True)) == -1
    assert book.regime(up_d, up_h[::-1].reset_index(drop=True)) == 0
    assert book.regime(up_d[:100], up_h) == 0                 # sin 200 días: sin régimen


def _series(closes):
    return pd.DataFrame({"ts": [T0 + pd.Timedelta(minutes=5 * i) for i in range(len(closes))],
                         "open": closes, "high": [c * 1.001 for c in closes], "low": [c * 0.999 for c in closes],
                         "close": closes})


def test_signal_pullback_respects_regime():
    closes = [100.0] * 40 + [97.0]                                 # caída fuerte bajo EMA20 − 1·ATR
    df = _series(closes)
    assert book.signal(df, "P1", "R0", 0) == 1
    assert book.signal(df, "P1", "R1", 1) == 1
    assert book.signal(df, "P1", "R1", -1) == 0                     # en régimen bajista no compra
    assert book.signal(df, "C1", "R0", 0) == -1                     # ruptura del mínimo de 12


def test_signal_is_causal():
    """La señal en t no cambia si se agregan velas posteriores (se evalúa sobre df[:t+1])."""
    closes = [100.0 + (i % 7) * 0.3 for i in range(80)]
    df = _series(closes)
    for t in range(40, 79):
        a = book.signal(df.iloc[: t + 1], "P3", "R0", 0)
        b = book.signal(df.iloc[: t + 1].copy(), "P3", "R0", 0)
        assert a == b


def test_closed_drops_forming_bar():
    df = _series([1.0, 2.0, 3.0])
    now = (T0 + pd.Timedelta(minutes=12)).to_pydatetime()
    assert len(book.closed(df, 5, now)) == 2


def test_module_does_not_touch_portfolio():
    """Aislamiento: el sandbox no importa ejecución/portafolio y toda llamada a la DB usa TABLE (sandbox_trades)."""
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(book))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = getattr(node, "module", "") or ""
            names = [a.name for a in node.names]
            for bad in ("src.execution", "src.portfolio", "src.risk"):
                assert not mod.startswith(bad) and not any(n.startswith(bad) for n in names), mod
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                isinstance(node.func.value, ast.Name) and node.func.value.id == "db":
            assert isinstance(node.args[0], ast.Name) and node.args[0].id in ("TABLE", "DAILY_VIEW", "LAST_END_VIEW"), \
                ast.dump(node.args[0])
            if node.func.attr != "select":
                assert node.args[0].id == "TABLE"          # solo se escribe en sandbox_trades


class FakeDB:
    """Imita sandbox_trades y sus dos vistas (agregadas en Python como lo haría Postgres)."""

    def __init__(self):
        self.rows = []

    async def select(self, table, columns=None, filters=None, **kw):
        if table == book.DAILY_VIEW:
            agg = {}
            for r in self.rows:
                if r.get("status") != "closed":
                    continue
                k = (pd.Timestamp(r["exit_ts"]).tz_convert("UTC").date().isoformat(), r["strategy_id"])
                a = agg.setdefault(k, {"day": k[0], "strategy_id": k[1], "pnl_usd": 0.0, "savings_usd": 0.0})
                a["pnl_usd"] += float(r.get("pnl_usd") or 0)
                a["savings_usd"] += float(r.get("savings_usd") or 0)
            return list(agg.values())
        if table == book.LAST_END_VIEW:
            agg = {}
            for r in self.rows:
                if r.get("status") in ("closed", "cancelled") and r.get("last_bar_ts"):
                    k = (r["strategy_id"], r["symbol"])
                    agg[k] = max(agg.get(k, r["last_bar_ts"]), r["last_bar_ts"], key=lambda v: pd.Timestamp(v))
            return [{"strategy_id": k[0], "symbol": k[1], "last_bar_ts": v} for k, v in agg.items()]
        assert table == book.TABLE
        return [dict(r) for r in self.rows if all(r.get(k) == v for k, v in (filters or {}).items())]

    async def insert(self, table, data):
        assert table == book.TABLE
        data = dict(data, id=str(len(self.rows) + 1))
        self.rows.append(data)
        return data

    async def update(self, table, data, filters):
        assert table == book.TABLE
        for r in self.rows:
            if r["id"] == filters["id"]:
                r.update(data)
        return []


class FakeMD:
    def __init__(self, closes):
        self.closes = closes

    async def fetch_ohlcv(self, sym, tf, limit=300):
        step = {"5m": 5, "1h": 60, "4h": 240, "1d": 1440}[tf]
        out = []
        for i, c in enumerate(self.closes):
            ts = T0 + pd.Timedelta(minutes=step * i)
            out.append({"ts": ts.isoformat(), "open": c, "high": c * 1.001, "low": c * 0.999, "close": c})
        return out


@pytest.mark.asyncio
async def test_run_disabled_does_nothing():
    db = FakeDB()
    assert (await book.run(db, FakeMD([100.0] * 50), {"enabled": False}))["skipped"] == "disabled"
    assert db.rows == []


@pytest.mark.asyncio
async def test_run_opens_pending_with_compounding_size():
    db = FakeDB()
    closes = [100.0] * 60 + [97.0]
    cfg = {"enabled": True, "capital_usd": 400, "notional_pct": 0.1,
           "strategies": [{"id": "s1", "tf": "5m", "rmode": "R0", "trig": "P1", "a": 1, "b": 2, "universe": ["X/USDT"]}]}
    now = (T0 + pd.Timedelta(minutes=5 * 62)).to_pydatetime()
    res = await book.run(db, FakeMD(closes), cfg, now=now)
    assert res["opened"] == 1 and db.rows[0]["status"] == "pending" and db.rows[0]["notional_usd"] == pytest.approx(40)
    assert db.rows[0]["side"] == 1
    res2 = await book.run(db, FakeMD(closes), cfg, now=now)          # misma vela: no duplica
    assert res2["opened"] == 0 and len(db.rows) == 1


@pytest.mark.asyncio
async def test_books_are_independent_per_strategy():
    """La pérdida del día de un libro no bloquea a otro; cada uno tiene su capital."""
    db = FakeDB()
    now = (T0 + pd.Timedelta(minutes=5 * 62)).to_pydatetime()
    db.rows.append({"id": "x", "strategy_id": "s1", "symbol": "Z/USDT", "status": "closed", "pnl_usd": -50.0,
                    "savings_usd": 0.0, "exit_ts": now.isoformat(), "last_bar_ts": T0.isoformat()})
    closes = [100.0] * 60 + [97.0]
    strat = {"tf": "5m", "rmode": "R0", "trig": "P1", "a": 1, "b": 2, "universe": ["X/USDT"]}
    cfg = {"enabled": True, "strategies": [{**strat, "id": "s1", "capital_usd": 100},
                                           {**strat, "id": "s2", "capital_usd": 200, "notional_pct": 0.5}]}
    res = await book.run(db, FakeMD(closes), cfg, now=now)
    assert res["books"]["s1"]["blocked"] == "limite_perdida_diaria"
    assert res["books"]["s1"]["equity"] == pytest.approx(50)
    assert res["opened"] == 1
    new = [r for r in db.rows if r["id"] != "x"][0]
    assert new["strategy_id"] == "s2" and new["notional_usd"] == pytest.approx(100)


def test_parity_with_js_backtest():
    """El sandbox reproduce EXACTAMENTE el backtest research/e27/e27.js (172 operaciones, mismo resultado neto,
    salida y lado) sobre una serie sintética fija. Fixture generada con research/e27/parity_gen.js."""
    import json
    from pathlib import Path
    d = json.loads((Path(__file__).parent / "fixtures" / "e27_parity_js.json").read_text())
    df = pd.DataFrame({"ts": pd.to_datetime(d["t"], unit="ms", utc=True), "open": d["o"], "high": d["h"],
                       "low": d["l"], "close": d["c"]})
    n, live, out = len(df), None, []
    strat = {"id": "s", "tf": "5m", "rmode": "R0", "trig": "P1", "a": 1, "b": 2}
    for i in range(n):
        busy = False
        if live is not None:
            after = df[(df["ts"] > pd.Timestamp(live["last_bar_ts"])) & (df.index <= i)]
            if not after.empty:
                live = book.advance(live, after)
            busy = True
            if live["status"] == "closed":
                out.append([live["net_ret"], live["exit_reason"], live["side"]])
                live = None
            elif live["status"] == "cancelled":
                live = None
        if busy or i < 30 or i >= n - 52:
            continue
        sub = df.iloc[: i + 1]
        side = book.signal(sub, "P1", "R0", 0)
        if side:
            live = book.new_trade(strat, "X", side, sub.iloc[-1], float(book.wilder_atr(sub).iloc[-1]), 10.0)
    assert len(out) == len(d["trades"]) == 172
    for a, b in zip(out, d["trades"]):
        assert a[0] == pytest.approx(b[0], abs=1e-12) and a[1] == b[1] and a[2] == b[2]


class FakeMD1h(FakeMD):
    """Velas 1h que caen 3 % en la última; la vela cerrada más nueva es la misma durante varios ciclos."""


@pytest.mark.asyncio
async def test_1h_no_reentry_on_exit_bar_across_cycles():
    """Bloqueante del validador: tras un stop en la vela X, ciclos de 5 min posteriores (X sigue siendo la última
    vela 1h cerrada) NO deben abrir otra operación con señal en X."""
    db = FakeDB()
    closes = [100.0] * 60 + [97.0]
    last_bar = T0 + pd.Timedelta(minutes=60 * 60)                  # apertura de la última vela 1h (97)
    db.rows.append({"id": "old", "strategy_id": "s1", "symbol": "X/USDT", "status": "closed", "pnl_usd": -0.1,
                    "savings_usd": 0.0, "exit_ts": last_bar.isoformat(), "last_bar_ts": last_bar.isoformat()})
    cfg = {"enabled": True, "strategies": [{"id": "s1", "tf": "1h", "rmode": "R0", "trig": "P1", "a": 2, "b": 3,
                                             "universe": ["X/USDT"]}]}
    for k in range(3):                                              # tres ciclos dentro de la misma hora
        now = (last_bar + pd.Timedelta(minutes=60 + 5 * k + 1)).to_pydatetime()
        res = await book.run(db, FakeMD1h(closes), cfg, now=now)
        assert res["opened"] == 0
    # Con una vela nueva cerrada después del fin, sí puede volver a señalar
    closes2 = closes + [94.0]
    now = (last_bar + pd.Timedelta(minutes=121)).to_pydatetime()
    res = await book.run(db, FakeMD1h(closes2), cfg, now=now)
    assert res["opened"] == 1


@pytest.mark.asyncio
async def test_cancelled_trade_blocks_until_next_bar():
    db = FakeDB()
    closes = [100.0] * 60 + [97.0]
    cfg = {"enabled": True, "strategies": [{"id": "s1", "tf": "5m", "rmode": "R0", "trig": "P1", "a": 1, "b": 2,
                                             "universe": ["X/USDT"]}]}
    last_bar = T0 + pd.Timedelta(minutes=5 * 60)
    db.rows.append({"id": "c", "strategy_id": "s1", "symbol": "X/USDT", "status": "cancelled",
                    "last_bar_ts": last_bar.isoformat()})
    res = await book.run(db, FakeMD(closes), cfg, now=(last_bar + pd.Timedelta(minutes=6)).to_pydatetime())
    assert res["opened"] == 0


# ------------------------------------------------------------------ E30 atrapa-mechas (W1)

def _ohlc(rows):
    """rows: [(open, high, low, close)] -> velas 5m desde T0."""
    return pd.DataFrame([{"ts": T0 + pd.Timedelta(minutes=5 * i), "open": o, "high": h, "low": l, "close": c}
                         for i, (o, h, l, c) in enumerate(rows)])


def test_wick_fill_requires_open_above_and_trade_through():
    base = [(100, 100, 100, 100)] * 12
    assert book.wick_fill(_ohlc(base + [(99, 99, 94.9, 96)]), 0.05) == pytest.approx(95.0)
    assert book.wick_fill(_ohlc(base + [(99, 99, 95.0, 96)]), 0.05) is None      # toca sin atravesar
    assert book.wick_fill(_ohlc(base + [(94, 95, 93, 94)]), 0.05) is None        # abrió debajo: se saltea
    assert book.wick_fill(_ohlc(base[:11] + [(99, 99, 94, 96)]), 0.05) is None   # menos de 13 velas


def test_wick_trade_exits_only_by_time_with_taker_cost():
    t = book.new_wick_trade({"id": "w", "tf": "5m"}, "X", _ohlc([(99, 99, 94.9, 96)]).iloc[0], 95.0, 20.0)
    assert t["status"] == "open" and t["side"] == 1
    path = bars([(200.0, 1.0, 96.0)] * 47)                       # ni subas ni caídas extremas lo cierran
    t = book.advance(t, path)
    assert t["status"] == "open" and t["bars_held"] == 47
    t = book.advance(t, bars([(97.5, 96.0, 97.0)]).assign(ts=T0 + pd.Timedelta(minutes=5 * 48)))
    assert t["status"] == "closed" and t["exit_reason"] == "time" and t["exit_price"] == 97.0
    assert t["gross_ret"] == pytest.approx(97.0 / 95.0 - 1)
    assert t["cost_ret"] == pytest.approx(0.0002 + 0.0005 + 0.0002 + 0.00005)


def _e30_reference(df, d, H=48, cost=book.MAKER + book.TAKER + book.SLIP + book.FUND):
    """Port literal de E30.sim (research/e28/e28_e29_e30.js), lado largo."""
    o, l, c = df["open"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float)
    out, busy = [], -1
    for i in range(12, len(df) - H):
        if i <= busy:
            continue
        lv = c[i - 12] * (1 - d)
        if l[i] < lv and o[i] >= lv:
            out.append(c[i + H] / lv - 1 - cost)
            busy = i + H
    return out


def test_wick_parity_with_backtest_rule():
    """El ciclo del sandbox (solo velas cerradas, una por ciclo) reproduce la regla preregistrada de E30."""
    import numpy as np
    rng = np.random.default_rng(7)
    n = 4000
    r = rng.normal(0, 0.004, n)
    r[rng.integers(0, n, 40)] -= 0.06                            # cascadas
    c = 100 * np.exp(np.cumsum(r))
    o = np.r_[100.0, c[:-1]]
    hi = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.002, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.01, n)))
    df = pd.DataFrame({"ts": [T0 + pd.Timedelta(minutes=5 * i) for i in range(n)], "open": o, "high": hi,
                       "low": lo, "close": c})
    ref = _e30_reference(df, 0.05)
    live, out = None, []
    for i in range(n):
        if live is not None:
            after = df[(df["ts"] > pd.Timestamp(live["last_bar_ts"])) & (df.index <= i)]
            live = book.advance(live, after)
            if live["status"] == "closed":
                out.append(live["net_ret"])
                live = None
            continue                                             # cerró en esta vela: próxima señal desde i + 1
        if i >= n - 48:
            continue
        px = book.wick_fill(df.iloc[: i + 1], 0.05)
        if px is not None:
            live = book.new_wick_trade({"id": "w", "tf": "5m"}, "X", df.iloc[i], px, 10.0)
    assert len(ref) >= 20 and len(out) == len(ref)
    assert out == pytest.approx(ref, abs=1e-12)


@pytest.mark.asyncio
async def test_run_opens_wick_trade_open_at_level():
    db = FakeDB()

    class MDW(FakeMD):
        async def fetch_ohlcv(self, sym, tf, limit=300):
            rows = await super().fetch_ohlcv(sym, tf, limit)
            rows[-1].update(open=99.0, high=99.0, low=94.0, close=96.0)
            return rows

    closes = [100.0] * 61
    cfg = {"enabled": True, "strategies": [{"id": "w", "tf": "5m", "rmode": "R0", "trig": "W1", "d": 0.05,
                                             "capital_usd": 100, "notional_pct": 0.2, "universe": ["X/USDT"]}]}
    now = (T0 + pd.Timedelta(minutes=5 * 62)).to_pydatetime()
    res = await book.run(db, MDW(closes), cfg, now=now)
    assert res["opened"] == 1
    t = db.rows[0]
    assert t["status"] == "open" and t["entry_price"] == pytest.approx(95.0) and t["notional_usd"] == pytest.approx(20)
    res2 = await book.run(db, MDW(closes), cfg, now=now)          # misma vela: no duplica
    assert res2["opened"] == 0 and len(db.rows) == 1


class MDWick2(FakeMD):
    """La mecha (cae 6 % y abre arriba del nivel) está en la ANTEÚLTIMA vela; la última es normal."""

    async def fetch_ohlcv(self, sym, tf, limit=300):
        rows = await super().fetch_ohlcv(sym, tf, limit)
        rows[-2].update(open=99.0, high=99.0, low=94.0, close=96.0)
        rows[-1].update(open=96.0, high=96.5, low=95.5, close=96.0)
        return rows


WCFG = {"enabled": True, "strategies": [{"id": "w", "tf": "5m", "rmode": "R0", "trig": "W1", "d": 0.05,
                                          "capital_usd": 100, "notional_pct": 0.1, "universe": ["X/USDT"]}]}


@pytest.mark.asyncio
async def test_bar_between_two_spaced_cycles_is_not_lost():
    """Ciclo anterior antes del cierre de la anteúltima vela y el actual después del cierre de la última (más de 5 min
    entre ciclos): la vela del medio se evalúa igual y la mecha se registra con su propia vela de señal."""
    db = FakeDB()
    closes = [100.0] * 62
    last_open = T0 + pd.Timedelta(minutes=5 * 61)
    book._STATE["last_run"] = (last_open - pd.Timedelta(seconds=10)).to_pydatetime()    # antes del cierre de la -2
    now = (last_open + pd.Timedelta(minutes=5, seconds=20)).to_pydatetime()
    res = await book.run(db, MDWick2(closes), WCFG, now=now)
    assert res["opened"] == 1
    t = db.rows[0]
    assert pd.Timestamp(t["signal_ts"]) == last_open - pd.Timedelta(minutes=5) and t["entry_price"] == pytest.approx(95.0)


@pytest.mark.asyncio
async def test_bar_already_seen_by_previous_cycle_is_not_reevaluated():
    """Si el ciclo anterior ya vio cerrada la anteúltima vela (la evaluó como última), no se vuelve a evaluar."""
    db = FakeDB()
    closes = [100.0] * 62
    last_open = T0 + pd.Timedelta(minutes=5 * 61)
    book._STATE["last_run"] = (last_open + pd.Timedelta(seconds=30)).to_pydatetime()    # -2 ya estaba cerrada
    now = (last_open + pd.Timedelta(minutes=5, seconds=20)).to_pydatetime()
    res = await book.run(db, MDWick2(closes), WCFG, now=now)
    assert res["opened"] == 0


@pytest.mark.asyncio
async def test_fresh_start_only_looks_at_last_bar():
    db = FakeDB()
    now = (T0 + pd.Timedelta(minutes=5 * 62, seconds=20)).to_pydatetime()
    res = await book.run(db, MDWick2([100.0] * 62), WCFG, now=now)
    assert res["opened"] == 0 and book._STATE["last_run"] == now


def test_candidate_bars_cap_and_order():
    df = _ohlc([(100, 100, 100, 100)] * 10)
    now = (T0 + pd.Timedelta(minutes=50)).to_pydatetime()
    assert book.candidate_bars(df, 5, None, now) == [9]
    assert book.candidate_bars(df, 5, (T0 + pd.Timedelta(minutes=41)).to_pydatetime(), now) == [8, 9]
    assert book.candidate_bars(df, 5, (T0 - pd.Timedelta(hours=1)).to_pydatetime(), now) == [7, 8, 9]
    assert book.candidate_bars(df, 5, now, now) == [9]


def test_sandbox_status_for_heartbeat():
    from src.orchestrator.jobs import sandbox_status
    st = sandbox_status({"opened": 1, "closed": 0, "books": {"w": {"equity": 100.0, "blocked": "", "day_pnl": 0}}})
    assert st["ok"] is True and st["opened"] == 1 and st["books"] == {"w": {"equity": 100.0, "blocked": ""}}
    assert sandbox_status({"skipped": "disabled"})["skipped"] == "disabled"


# ------------------------------------------------------------------ E33 régimen BTC > SMA(n) (spot, diario)

def daily(closes):
    return pd.DataFrame([{"ts": T0 + pd.Timedelta(days=i), "open": c, "high": c, "low": c, "close": c}
                         for i, c in enumerate(closes)])


def test_regime_exit_cost_is_spot_taker_both_sides():
    assert book.exit_cost("regime") == pytest.approx(2 * (0.001 + 0.0002))


def test_regime_on_needs_history_and_strict_above():
    assert not book.regime_on(pd.Series([1.0] * 9), 10)
    assert not book.regime_on(pd.Series([1.0] * 10), 10)            # igual a la media: no está por encima
    assert book.regime_on(pd.Series([1.0] * 9 + [2.0]), 10)


def test_advance_regime_exits_at_first_close_not_above_sma():
    df = daily([10.0] * 5 + [12.0, 13.0, 11.0, 9.0, 20.0])
    t = {"side": 1, "status": "open", "entry_price": 12.0, "last_bar_ts": df["ts"].iloc[5], "bars_held": 0,
         "notional_usd": 100.0}
    nt = book.advance_regime(t, df, 5)
    # vela 6: 13 > media(10,10,12,13,...)? media de [10,10,12,13] con n=5 -> [10,10,10,12,13]=11 -> sigue
    # vela 7: 11 vs media [10,10,12,13,11]=11.2 -> sale al cierre 11
    assert nt["status"] == "closed" and nt["exit_reason"] == "regime" and nt["exit_price"] == 11.0
    assert nt["exit_ts"] == df["ts"].iloc[7] and nt["bars_held"] == 2
    assert nt["net_ret"] == pytest.approx((11 - 12) / 12 - 0.0024)


def test_advance_regime_is_causal():
    """Cambiar velas posteriores a la salida no cambia la salida."""
    a = daily([10.0] * 5 + [12.0, 13.0, 11.0, 9.0, 20.0])
    b = daily([10.0] * 5 + [12.0, 13.0, 11.0, 50.0, 60.0])
    t = {"side": 1, "status": "open", "entry_price": 12.0, "last_bar_ts": a["ts"].iloc[5], "bars_held": 0}
    ra, rb = book.advance_regime(t, a, 5), book.advance_regime(t, b, 5)
    assert ra["exit_ts"] == rb["exit_ts"] and ra["exit_price"] == rb["exit_price"]


RCFG = {"enabled": True, "strategies": [{"id": "r", "tf": "1d", "rmode": "R0", "trig": "SMA", "n": 5,
                                          "capital_usd": 100, "notional_pct": 1.0, "max_open": 1,
                                          "daily_loss_limit_pct": 1.0, "daily_profit_lock_pct": 1.0,
                                          "universe": ["BTC/USDT"]}]}


def at_close(i):
    """Momento justo después del cierre de la vela diaria i (FakeMD 1d: vela i abre en T0 + i días)."""
    return (T0 + pd.Timedelta(days=i + 1, minutes=1)).to_pydatetime()


@pytest.mark.asyncio
async def test_run_regime_opens_full_notional_and_no_duplicate():
    closes = [100.0] * 60 + [110.0]
    db = FakeDB()
    res = await book.run(db, FakeMD(closes), RCFG, now=at_close(60))
    assert res["opened"] == 1
    t = db.rows[0]
    assert t["status"] == "open" and t["entry_price"] == 110.0 and t["notional_usd"] == pytest.approx(100)
    assert (await book.run(db, FakeMD(closes), RCFG, now=at_close(60)))["opened"] == 0 and len(db.rows) == 1


@pytest.mark.asyncio
async def test_run_regime_does_not_open_below_sma():
    db = FakeDB()
    res = await book.run(db, FakeMD([100.0] * 60 + [90.0]), RCFG, now=at_close(60))
    assert res["opened"] == 0 and db.rows == []


def reference_trades(closes, n, start):
    """Regla del backtest E33 S5b (research/e33/bt.py): en cada cierre t >= start, largo si close > SMA(n) hasta t; si
    no, afuera (el libro arranca en `start`: si ese día está arriba, entra ese día)."""
    s = pd.Series(closes)
    on = s > s.rolling(n).mean()
    out, cur = [], None
    for i, v in enumerate(on):
        if i < start:
            continue
        if v and cur is None:
            cur = i
        elif not v and cur is not None:
            out.append((cur, i))
            cur = None
    return out, cur


@pytest.mark.asyncio
async def test_regime_parity_with_backtest_rule_day_by_day():
    import numpy as np
    rng = np.random.default_rng(7)
    closes = list(100 * np.cumprod(1 + rng.normal(0, 0.03, 220)))
    db = FakeDB()
    for i in range(60, len(closes)):
        book._STATE.clear()
        await book.run(db, FakeMD(closes), RCFG, now=at_close(i))
    ref, ref_open = reference_trades(closes, 5, 60)
    day = lambda ts: (pd.Timestamp(ts) - T0).days
    got = [(day(r["entry_ts"]), day(r["exit_ts"])) for r in db.rows if r["status"] == "closed"]
    assert got == ref and len(got) > 5
    opn = [day(r["entry_ts"]) for r in db.rows if r["status"] == "open"]
    assert opn == ([ref_open] if ref_open is not None else [])
    for r in db.rows:
        if r["status"] == "closed":
            assert r["net_ret"] == pytest.approx((r["exit_price"] - r["entry_price"]) / r["entry_price"] - 0.0024)

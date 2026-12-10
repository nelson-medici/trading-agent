"""E31 Parte B: detectores F1–F9 (puros), z solo con pasado, enfriamiento, entrada, retornos/funding, archivos del
grabador, idempotencia con una base falsa y config apagada. Sin red: HTTP simulado."""
import gzip
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from src.research import event_scanner as es

B = es.BAR_MS
T0 = int(pd.Timestamp("2026-12-01 00:00", tz="UTC").timestamp() * 1000)
N = 5 * 288                      # 5 días de velas de 5m
LAST = T0 + (N - 1) * B


def market(n=N, seed=1, oi_step=0.0005):
    """Serie sintética tranquila: OI y precio con ruido pequeño, flujo ~50/50, ratio L/S ~1."""
    rng = np.random.default_rng(seed)
    idx = T0 + np.arange(n) * B
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.0003, n)))
    oi = 1e6 * np.exp(np.cumsum(rng.normal(0, oi_step, n)))
    vol = np.full(n, 100.0) * (1 + rng.normal(0, 0.02, n))
    tbuy = vol * (0.5 + rng.normal(0, 0.01, n))
    ls = 1.0 + rng.normal(0, 0.02, n)
    return pd.DataFrame({"open": np.r_[close[0], close[:-1]], "high": close * 1.0005, "low": close * 0.9995,
                         "close": close, "vol": vol, "tbuy": tbuy, "oi": oi, "ls": ls}, index=idx)


def fams(events):
    return sorted(e.family for e in events)


def test_f1_long_sweep_fires_and_f2_on_up_move():
    df = market()
    df.loc[LAST, "oi"] = df.loc[LAST - 3 * B, "oi"] * 0.97     # OI cae 3 % en 15 m
    df.loc[LAST, "close"] = df.loc[LAST - 3 * B, "close"] * 0.99
    ev = es.detect_market(df, LAST, LAST)
    assert fams(ev) == ["F1"] and ev[0].fade_side == "long"
    assert ev[0].window_days is not None and ev[0].window_days >= 3
    df.loc[LAST, "close"] = df.loc[LAST - 3 * B, "close"] * 1.01
    assert fams(es.detect_market(df, LAST, LAST)) == ["F2"]
    assert es.FADE_SIDE["F2"] == "short"


def test_no_event_on_quiet_series_or_sweep_without_price_move():
    df = market()
    assert es.detect_market(df, LAST - 50 * B, LAST) == []
    df.loc[LAST, "oi"] = df.loc[LAST - 3 * B, "oi"] * 0.97
    df.loc[LAST, "close"] = df.loc[LAST - 3 * B, "close"]            # r15 = 0: ni F1 ni F2
    assert es.detect_market(df, LAST, LAST) == []


def test_f3_f4_leveraged_loading():
    df = market()
    df.loc[LAST, "oi"] = df.loc[LAST - 12 * B, "oi"] * 1.05
    df.loc[LAST, "close"] = df.loc[LAST - 12 * B, "close"] * 1.01
    assert fams(es.detect_market(df, LAST, LAST)) == ["F3"]
    df.loc[LAST, "close"] = df.loc[LAST - 12 * B, "close"] * 0.99
    assert fams(es.detect_market(df, LAST, LAST)) == ["F4"]
    assert (es.FADE_SIDE["F3"], es.FADE_SIDE["F4"]) == ("short", "long")


def test_f6_taker_flow_bursts():
    df = market()
    for ts in (LAST - 2 * B, LAST - B, LAST):                        # 3 velas con 85 % de compra agresora
        df.loc[ts, "tbuy"] = df.loc[ts, "vol"] * 0.85
    ev = es.detect_market(df, LAST, LAST)
    assert "F6a" in fams(ev) and es.FADE_SIDE["F6a"] == "short"
    for ts in (LAST - 2 * B, LAST - B, LAST):
        df.loc[ts, "tbuy"] = df.loc[ts, "vol"] * 0.15
    assert "F6b" in fams(es.detect_market(df, LAST, LAST))


def test_f7_crowd_ratio():
    df = market()
    df.loc[LAST, "ls"] = 1.3
    assert fams(es.detect_market(df, LAST, LAST)) == ["F7a"]
    df.loc[LAST, "ls"] = 0.7
    assert fams(es.detect_market(df, LAST, LAST)) == ["F7b"]


def test_f5_funding_thresholds_and_bar_alignment():
    S = int(pd.Timestamp("2026-12-05 08:00:00.007", tz="UTC").timestamp() * 1000)
    ev = es.detect_funding([(S, 0.0006), (S + 8 * 3600_000, -0.0004), (S + 16 * 3600_000, 0.0004)],
                           S - 2 * B, S + 24 * 3600_000)
    assert fams(ev) == ["F5a", "F5b"]
    a = ev[0]
    assert a.bar_ts == S // 60_000 * 60_000 - B                      # la vela que cierra en el corte
    row = es.make_row(a, "BTC")
    assert ms_of(row["entry_ts"]) == S // 60_000 * 60_000 + B        # primera vela posterior al corte
    assert es.detect_funding([(S, 0.0005)], S - 2 * B, S)[0].family == "F5a"      # umbral inclusivo
    assert es.detect_funding([(S, -0.0003)], S - 2 * B, S)[0].family == "F5b"


def ms_of(x):
    return es.ms_of(x)


def test_z_uses_only_past_data():
    df = market()
    df.loc[LAST - 5 * B, "oi"] = df.loc[LAST - 8 * B, "oi"] * 0.97
    df.loc[LAST - 5 * B, "close"] = df.loc[LAST - 8 * B, "close"] * 0.99
    base = es.detect_market(df, LAST - 5 * B, LAST - 5 * B)
    df2 = df.copy()
    df2.loc[LAST - 4 * B:, ["oi", "close", "ls", "tbuy"]] *= 5      # el futuro cambia de forma drástica
    again = es.detect_market(df2, LAST - 5 * B, LAST - 5 * B)
    assert fams(base) == fams(again) == ["F1"]
    assert base[0].z == pytest.approx(again[0].z)


def test_current_bar_excluded_from_window_and_min_history():
    x = pd.Series(np.r_[np.zeros(10), 5.0] + np.r_[np.arange(10) % 2 * 0.01, 0])
    z, n = es.rolling_z(x, 30 * 288, 3)
    assert n.iloc[-1] == 10                                          # no incluye la vela actual
    z, n = es.rolling_z(x, 30 * 288, es.MIN_BARS)
    assert z.isna().all()                                            # < 3 días: no se evalúa
    df = market(n=2 * 288)                                           # solo 2 días de historia
    df.loc[df.index[-1], "ls"] = 2.0
    assert es.detect_market(df, int(df.index[-1]), int(df.index[-1])) == []


def test_upto_excludes_unclosed_bars():
    df = market()
    df.loc[LAST, "ls"] = 1.3
    assert es.detect_market(df, LAST, LAST - B) == []


def ev(family, bar_ts):
    return es.Event(family, bar_ts, 1.0, 5.0, 5.0)


def test_cooldown_4h_per_family_and_symbol():
    e = [ev("F1", T0), ev("F1", T0 + 47 * B), ev("F1", T0 + 48 * B), ev("F2", T0 + B)]
    kept = es.apply_cooldown(e, {})
    assert [(k.family, k.bar_ts) for k in kept] == [("F1", T0), ("F2", T0 + B), ("F1", T0 + 48 * B)]
    # un evento previo en la base suprime, pero el mismo evento ya guardado pasa (idempotencia del upsert)
    assert es.apply_cooldown([ev("F1", T0 + 10 * B)], {"F1": [T0]}) == []
    assert len(es.apply_cooldown([ev("F1", T0)], {"F1": [T0]})) == 1


def test_entry_delay_is_ten_minutes():
    row = es.make_row(ev("F1", T0), "ETH")
    assert row["symbol"] == "ETH/USDT" and row["fade_side"] == "long"
    assert ms_of(row["entry_ts"]) - ms_of(row["bar_ts"]) == 10 * 60_000
    assert row["pending"] is True


# ---- retornos y funding

def bars_for_resolution(entry_ms, n=300, price=100.0, drift=0.0001):
    idx = entry_ms + np.arange(n) * B
    opens = price * (1 + drift) ** np.arange(n)
    return pd.DataFrame({"open": opens, "close": opens * (1 + drift), "high": opens, "low": opens,
                         "vol": 1.0, "tbuy": 0.5, "oi": 1.0, "ls": 1.0}, index=idx)


def test_resolution_returns_and_funding_math():
    entry = ms_of("2026-12-05 07:55")
    row = {"entry_ts": es.iso(entry), "entry_price": None, "ret_long_1h": None, "ret_long_4h": None,
           "ret_long_24h": None}
    df = bars_for_resolution(entry, n=200)                           # 24 h aún no existe
    fund = [(ms_of("2026-12-05 08:00") + 5, 0.0002)]                 # corte con unos ms de atraso: dentro de 1 h
    upd = es.resolve_row(row, df, fund, funding_through=entry + 24 * 3600_000)
    assert upd["entry_price"] == pytest.approx(100.0)
    # 1 h completa en la vela 12 (índice 11): cierre = apertura11 * (1+drift)
    assert upd["ret_long_1h"] == pytest.approx(100 * (1.0001) ** 12 / 100 - 1)
    assert upd["funding_long_1h"] == pytest.approx(0.0002) and upd["funding_long_4h"] == pytest.approx(0.0002)
    assert "ret_long_24h" not in upd and "pending" not in upd       


def test_all_horizons_mark_not_pending_and_24h_needs_bar():
    entry = ms_of("2026-12-05 07:55")
    row = {"entry_ts": es.iso(entry), "entry_price": 100.0}
    short = bars_for_resolution(entry, n=287)                        # falta la vela que completa 24 h
    upd = es.resolve_row(row, short, [], funding_through=entry + 30 * 3600_000)
    assert "ret_long_4h" in upd and "ret_long_24h" not in upd and "pending" not in upd
    upd = es.resolve_row(row, bars_for_resolution(entry, n=288), [], funding_through=entry + 30 * 3600_000)
    assert upd["pending"] is False


def test_resolution_waits_for_funding_to_be_current():
    entry = ms_of("2026-12-05 07:55")
    row = {"entry_ts": es.iso(entry), "entry_price": 100.0}
    upd = es.resolve_row(row, bars_for_resolution(entry), [], funding_through=entry + 30 * 60_000)
    assert upd == {}


def test_funding_window_boundaries_strictly_inside():
    entry, exit_ = ms_of("2026-12-05 08:05"), ms_of("2026-12-05 16:05")
    f = [(ms_of("2026-12-05 08:00"), 0.001),                         # justo antes de la entrada: fuera
         (entry, 0.002),                                             # igual a la entrada: fuera (estricto)
         (ms_of("2026-12-05 16:00") + 3, 0.004),                     # dentro
         (exit_, 0.008),                                             # igual a la salida: dentro (cerrado)
         (exit_ + 60_000, 0.016)]                                    # después: fuera
    assert es.funding_between(f, entry, exit_) == pytest.approx(0.012)


def test_net_returns_sign_for_short_side():
    nl, ns = es.net_returns(0.01, 0.0002)
    assert nl == pytest.approx(0.01 - 0.0014 - 0.0002)
    assert ns == pytest.approx(-0.01 - 0.0014 + 0.0002)
    nl, ns = es.net_returns(-0.01, -0.0003)                          # funding negativo: el largo cobra, el corto paga
    assert nl == pytest.approx(-0.01 - 0.0014 + 0.0003) and ns == pytest.approx(0.01 - 0.0014 - 0.0003)


# ---- archivos del grabador (F8 / F9)

def liq_frame(spike_usd=2e6, day_bars=4 * 288, seed=3):
    rng = np.random.default_rng(seed)
    ts = T0 + np.arange(day_bars) * B
    usd = rng.uniform(5_000, 15_000, day_bars)
    rows = [{"ts_ms": int(t) + 1000, "side": "SELL" if i % 2 else "BUY", "usd": float(u)}
            for i, (t, u) in enumerate(zip(ts, usd))]
    last = int(ts[-1])
    rows.append({"ts_ms": last + 2000, "side": "SELL", "usd": spike_usd})
    return pd.DataFrame(rows), last


def test_f8_long_liquidation_cascade_and_floor():
    liq, last = liq_frame()
    ev = es.detect_liquidations(liq, last, last)
    assert fams(ev) == ["F8a"] and es.FADE_SIDE["F8a"] == "long" and ev[0].metric > 2e6
    liq.loc[liq.index[-1], "side"] = "BUY"
    assert fams(es.detect_liquidations(liq, last, last)) == ["F8b"] and es.FADE_SIDE["F8b"] == "short"
    liq.loc[liq.index[-1], "usd"] = 100.0                            # por debajo del piso de USD
    assert es.detect_liquidations(liq, last, last) == []


def test_f9_book_imbalance_both_directions():
    rng = np.random.default_rng(5)
    idx = T0 + np.arange(2 * 288) * B
    s = pd.Series(rng.normal(0, 0.05, len(idx)), index=idx)
    s.iloc[-1] = 0.6
    ev = es.detect_book(s, int(idx[-1]), int(idx[-1]))
    assert fams(ev) == ["F9a"] and es.FADE_SIDE["F9a"] == "short" and es.FADE_SIDE["F9b"] == "long"
    s.iloc[-1] = -0.6
    assert fams(es.detect_book(s, int(idx[-1]), int(idx[-1]))) == ["F9b"]
    short = s.iloc[-100:].copy()                                     # menos de 12 h de historia
    assert es.detect_book(short, int(idx[-1]), int(idx[-1])) == []


def test_read_recorder_files(tmp_path):
    now = ms_of("2026-12-05 12:00")
    liq_dir = tmp_path / "_liquidations"
    liq_dir.mkdir()
    (liq_dir / "2026-12-05.csv").write_text(
        "ts_ms,symbol,side,price,avg_price,qty,usd\n"
        f"{now - 1000},BTCUSDT,SELL,100,100,1,1000.5\n{now - 500},ETHUSDT,BUY,10,10,1,50\n")
    with gzip.open(liq_dir / "2026-12-04.csv.gz", "wt") as f:        # el día anterior ya viene comprimido
        f.write("ts_ms,symbol,side,price,avg_price,qty,usd\n" f"{now - 86_400_000},BTCUSDT,BUY,100,100,1,77\n")
    liq = es.read_liquidations(tmp_path, "BTC", now)
    assert sorted(liq["usd"]) == [77.0, 1000.5] and set(liq["side"]) == {"SELL", "BUY"}
    assert es.read_liquidations(tmp_path / "nada", "BTC", now) is None      # sin archivos: se omite en silencio

    book = tmp_path / "BTCUSDT"
    book.mkdir()
    t = now // 1000 - now // 1000 % 300                              # inicio de vela en segundos
    (book / "2026-12-05.csv").write_text(
        "ts,bid,imb10\n" f"{t},1,0.2\n{t + 1},1,0.4\n{t + 301},1,-0.5\n{t + 2},1,\n")
    s = es.read_book_imb(tmp_path, "BTC", now)
    assert s[t * 1000] == pytest.approx(0.3) and s[(t + 300) * 1000] == pytest.approx(-0.5)
    assert es.read_book_imb(tmp_path / "nada", "BTC", now) is None


# ---- ciclo con base falsa y HTTP simulado

class FakeDB:
    def __init__(self, cfg_rows=None):
        self.rows, self.alerts, self.updates = [], [], []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        if table == es.STATS_VIEW:
            return [{"family": "F1", "variant": "fade", "horizon": "1h", "n": 3, "win_rate": 0.66667, "ev_net": 0.002,
                     "pf": 1.5}]
        out = [r for r in self.rows if all(r.get(k) == v for k, v in (filters or {}).items())]
        return [dict(r) for r in out]

    async def upsert(self, table, data, on_conflict=None, ignore_duplicates=False):
        keys = on_conflict.split(",")
        new = []
        for r in data:
            k = tuple(str(r[c]) for c in keys)
            if any(tuple(str(x[c]) for c in keys) == k for x in self.rows):
                continue
            r = {**r, "id": f"id{len(self.rows)}"}
            self.rows.append(r)
            new.append(r)
        return new

    async def update(self, table, data, filters):
        for r in self.rows:
            if all(r.get(k) == v for k, v in filters.items()):
                r.update(data)
        self.updates.append((data, filters))
        return []

    async def insert(self, table, data):
        self.alerts.append((table, data))
        return data


class NoNet:
    """get() simulado: sin eventos; cuenta llamadas."""
    def __init__(self):
        self.calls = []

    async def __call__(self, path, params):
        self.calls.append(path)
        return []


NOW = datetime(2026, 12, 5, 12, 0, 45, tzinfo=timezone.utc)


async def test_disabled_config_does_no_work(tmp_path):
    db, net = FakeDB(), NoNet()
    assert await es.run(db, net, {"enabled": False}, NOW, tmp_path, tmp_path) == {"skipped": "disabled"}
    assert await es.run(db, net, None, NOW, tmp_path, tmp_path) == {"skipped": "disabled"}
    assert net.calls == [] and db.rows == [] and not list(tmp_path.iterdir())
    assert await es.daily_report(db, {"enabled": False}) == {"skipped": "disabled"} and db.alerts == []


async def test_run_idempotent_insert_and_resolution(tmp_path, monkeypatch):
    now_ms = int(NOW.timestamp() * 1000)
    bar = es.last_closed_bar(now_ms) - 2 * B
    ev_ = es.Event("F1", bar, -0.05, -5.0, 4.0)
    monkeypatch.setattr(es, "detect_market", lambda df, s, u: [ev_] if int(s) <= bar <= int(u) else [])
    db, net = FakeDB(), NoNet()
    cfg = {"enabled": True, "symbols": ["BTC/USDT"]}
    r1 = await es.run(db, net, cfg, NOW, tmp_path, tmp_path)
    assert r1["events"] == 1 and len(db.rows) == 1
    r2 = await es.run(db, net, cfg, NOW, tmp_path, tmp_path)         # misma corrida otra vez: no duplica
    assert r2["events"] == 0 and len(db.rows) == 1
    assert db.rows[0]["symbol"] == "BTC/USDT" and db.rows[0]["family"] == "F1"
    assert "/fapi/v1/premiumIndex" in net.calls


async def test_run_resolves_pending_with_cached_bars(tmp_path):
    entry = ms_of("2026-12-05 08:00")
    now = datetime(2026, 12, 5, 12, 1, 45, tzinfo=timezone.utc)      # 4 h + margen de 60 s del funding: 1 h y 4 h resueltos
    now_ms = int(now.timestamp() * 1000)
    df = bars_for_resolution(entry, n=(now_ms - entry) // B)
    es.save_cache(tmp_path, "BTC", df, now_ms)
    es.save_state(tmp_path, {"funding": {"BTCUSDT": [[entry + 3600_000, 0.0001]]}, "funding_through": {"BTCUSDT": now_ms},
                             "next_funding": {}})
    db = FakeDB()
    db.rows.append({"id": "x", "symbol": "BTC/USDT", "family": "F1", "bar_ts": es.iso(entry - 2 * B),
                    "entry_ts": es.iso(entry), "entry_price": None, "pending": True, "fade_side": "long",
                    "ret_long_1h": None, "ret_long_4h": None, "ret_long_24h": None})
    out = await es.run(db, NoNet(), {"enabled": True, "symbols": ["BTC"]}, now, tmp_path, tmp_path)
    r = db.rows[0]
    assert out["resolved"] == 2 and r["ret_long_1h"] is not None and r["ret_long_4h"] is not None
    assert r["ret_long_24h"] is None and r["pending"] is True and r["entry_price"] == pytest.approx(100.0)
    assert r["funding_long_4h"] == pytest.approx(0.0001)


async def test_sync_series_incremental_parsing_and_backoff(tmp_path):
    now_ms = int(NOW.timestamp() * 1000)
    first = es.last_closed_bar(now_ms) - 2 * B
    calls = []

    async def get(path, params):
        calls.append(path)
        if path == "/fapi/v1/klines":
            return [[first + i * B, "1", "2", "0.5", "1.5", "10", 0, "0", 1, "6", "0", "0"] for i in range(4)]  # 4ª en curso
        if path.endswith("openInterestHist"):
            return [{"timestamp": first + (i + 1) * B, "sumOpenInterest": "1000"} for i in range(3)]
        return [{"timestamp": first + (i + 1) * B, "longShortRatio": "1.1"} for i in range(3)]

    data = {"BTC": es.load_cache(tmp_path, "BTC")}
    await es.sync_series(get, data, ["BTC"], now_ms, budget=20)
    df = data["BTC"]
    assert list(df.index) == [first, first + B, first + 2 * B]      # la vela en curso se descarta
    assert df["tbuy"].iloc[0] == 6.0 and df["oi"].notna().all() and df["ls"].iloc[0] == 1.1

    async def banned(path, params):
        raise es.Backoff("HTTP 429")
    out = await es.run(FakeDB(), banned, {"enabled": True, "symbols": ["BTC"]}, NOW, tmp_path, tmp_path)
    assert "backoff" in out                                         # no revienta: sigue con lo que hay en disco


def test_report_format_and_view_semantics():
    txt = es.format_report([{"family": "F1", "variant": "fade", "horizon": "4h", "n": 3, "win_rate": 0.6667,
                             "ev_net": 0.002, "pf": 1.5}])
    assert "F1 fade 4h: n 3, acierto 67%, EV neto +0.20 %, PF 1.50" in txt
    assert es.format_report([]) == "Sin eventos resueltos todavía."


async def test_daily_report_inserts_research_alert():
    db = FakeDB()
    await es.daily_report(db, {"enabled": True})
    table, row = db.alerts[0]
    assert table == "alerts" and row["category"] == "research" and row["title"] == "[E31] eventos en sombra"


def test_universe_and_symbol_normalization():
    assert len(es.UNIVERSE) == 20 and "1000PEPE" in es.UNIVERSE
    assert es.api_symbol("BTC/USDT") == "BTCUSDT" and es.db_symbol("1000PEPE") == "1000PEPE/USDT"
    assert es.normalize_symbols({"symbols": ["eth", "SOL/USDT"]}) == ["ETH", "SOL"]
    assert es.normalize_symbols({}) == es.UNIVERSE


def test_view_net_sign_logic_in_migration():
    """La vista calcula el neto por lado: largo = ret − 0,0014 − funding; corto = −ret − 0,0014 + funding (validador)."""
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[3] / "supabase/migrations/026_event_shadow_signals.sql").read_text()
    flat = " ".join(sql.split())
    assert "case when (v.variant = 'fade') = (s.fade_side = 'long') then h.ret - 0.0014 - coalesce(h.fund, 0) else -h.ret - 0.0014 + coalesce(h.fund, 0) end" in flat


def test_sync_funding_uses_cut_announced_before_refresh():
    """S2: si el corte anunciado antes de refrescar premiumIndex ya pasó, se pide funding aunque no hayan pasado 30 min."""
    import asyncio
    calls = []

    async def get(path, params):
        calls.append(params["symbol"])
        return []
    now_ms = 1_800_000_000_000
    state = {"funding": {}, "funding_through": {"BTCUSDT": now_ms - 60_000},
             "next_funding": {"BTCUSDT": now_ms + 8 * 3600_000}}          # ya refrescado al corte siguiente
    asyncio.run(es.sync_funding(get, state, ["BTC"], {}, now_ms, cuts={"BTCUSDT": now_ms - 30_000}))
    assert calls == ["BTCUSDT"]
    calls.clear()
    asyncio.run(es.sync_funding(get, state, ["BTC"], {}, now_ms))          # sin el corte previo no se habría pedido
    assert calls == []

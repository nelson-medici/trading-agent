"""Cachés que bajan el egress de Supabase: velas (ohlcv), upsert sin eco, config compartida y triggers 'watching'.

Un cliente PostgREST falso en memoria cuenta las filas que "salen" de la base para verificar que el
resultado es idéntico al de la consulta directa y que el tráfico baja."""
import asyncio

import pytest

import src.core.config as config_mod
import src.core.db as db_mod
from src.core.config import DBConfig
from src.core.db import DB


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, client, table):
        self.c, self.table, self.cols, self.flt, self.order_col, self.desc = client, table, "*", [], None, False
        self.lim, self.op, self.payload, self.kwargs = None, "select", None, {}

    def select(self, cols):
        self.cols = cols
        return self

    def eq(self, k, v):
        self.flt.append((k, "eq", v)); return self

    def gte(self, k, v):
        self.flt.append((k, "gte", v)); return self

    def gt(self, k, v):
        self.flt.append((k, "gt", v)); return self

    def in_(self, k, v):
        self.flt.append((k, "in", list(v))); return self

    def order(self, col, desc=False):
        self.order_col, self.desc = col, desc; return self

    def limit(self, n):
        self.lim = n; return self

    def upsert(self, data, **kw):
        self.op, self.payload, self.kwargs = "upsert", data, kw; return self

    def insert(self, data, **kw):
        self.op, self.payload, self.kwargs = "insert", data, kw; return self

    def update(self, data, **kw):
        self.op, self.payload = "update", data; return self

    def _match(self, r):
        for k, op, v in self.flt:
            if op == "eq" and r.get(k) != v:
                return False
            if op == "gte" and not (r.get(k) >= v):
                return False
            if op == "gt" and not (r.get(k) > v):
                return False
            if op == "in" and r.get(k) not in v:
                return False
        return True

    def execute(self):
        rows = self.c.tables.setdefault(self.table, [])
        self.c.calls.append((self.table, self.op, self.cols, tuple(self.flt), self.lim))
        if self.op == "upsert":
            data = self.payload if isinstance(self.payload, list) else [self.payload]
            for d in data:
                key = tuple(d[k] for k in self.kwargs.get("on_conflict", "").split(",") if k)
                for r in rows:
                    if key and tuple(r.get(k) for k in self.kwargs["on_conflict"].split(",")) == key:
                        r.update(d); break
                else:
                    rows.append(dict(d))
            if self.kwargs.get("returning") is not None and self.kwargs["returning"].value == "minimal":
                return _Res([])
            self.c.rows_out += len(data)
            return _Res([dict(d) for d in data])
        if self.op == "insert":
            data = self.payload if isinstance(self.payload, list) else [self.payload]
            rows.extend(dict(d) for d in data)
            return _Res([dict(d) for d in data])
        if self.op == "update":
            for r in rows:
                if self._match(r):
                    r.update(self.payload)
            return _Res([])
        out = [r for r in rows if self._match(r)]
        if self.order_col:
            out = sorted(out, key=lambda r: r[self.order_col], reverse=self.desc)
        if self.lim:
            out = out[: self.lim]
        out = out[: self.c.max_rows]
        if self.cols != "*":
            cs = self.cols.split(",")
            out = [{c: r.get(c) for c in cs} for r in out]
        else:
            out = [dict(r) for r in out]
        self.c.rows_out += len(out)
        return _Res(out)


class _Client:
    def __init__(self):
        self.tables, self.calls, self.rows_out = {}, [], 0
        self.max_rows = 10 ** 9

    def table(self, name):
        return _Query(self, name)


def _db():
    d = DB.__new__(DB)
    d.client = _Client()
    d._ohlcv_cache = {}
    return d


def _candle(sym, tf, i, close=None):
    return {"symbol": sym, "timeframe": tf, "ts": f"2026-12-26T{i // 60:02d}:{i % 60:02d}:00+00:00",
            "open": 1.0 + i, "high": 2.0 + i, "low": 0.5 + i, "close": close if close is not None else 1.5 + i,
            "volume": 10.0 + i}


def _direct(db, sym, tf, limit, cols=None):
    rows = [r for r in db.client.tables["ohlcv"] if r["symbol"] == sym and r["timeframe"] == tf]
    rows = sorted(rows, key=lambda r: r["ts"], reverse=True)[:limit]
    return [dict(r) if cols is None else {c: r[c] for c in cols} for r in rows]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def clock(monkeypatch):
    t = {"now": 1000.0}
    monkeypatch.setattr(db_mod.time, "monotonic", lambda: t["now"])
    return t


def test_ohlcv_cache_matches_direct_query_and_cuts_rows(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("BTC/USDT", "1h", i) for i in range(300)]
    first = run(db.select("ohlcv", filters={"symbol": "BTC/USDT", "timeframe": "1h"}, order_by="-ts", limit=100))
    assert first == _direct(db, "BTC/USDT", "1h", 100)
    out_after_first = db.client.rows_out
    # nueva vela + la última cambia (vela abierta)
    db.client.tables["ohlcv"][-1]["close"] = 999.0
    db.client.tables["ohlcv"].append(_candle("BTC/USDT", "1h", 300))
    clock["now"] += 60
    cols = ["ts", "open", "high", "low", "close", "volume"]
    second = run(db.select("ohlcv", cols, {"symbol": "BTC/USDT", "timeframe": "1h"}, "-ts", 50))
    assert second == _direct(db, "BTC/USDT", "1h", 50, cols)
    assert second[1]["close"] == 999.0
    assert db.client.rows_out - out_after_first == 2  # solo el delta (última conocida + nueva)


def test_ohlcv_cache_respects_poll_interval_and_write_invalidation(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("ETH/USDT", "5m", i) for i in range(60)]
    q = dict(filters={"symbol": "ETH/USDT", "timeframe": "5m"}, order_by="-ts", limit=50)
    run(db.select("ohlcv", **q))
    n_calls = len(db.client.calls)
    clock["now"] += 1
    run(db.select("ohlcv", **q))
    assert len(db.client.calls) == n_calls  # dentro del intervalo mínimo: sin consulta
    # una escritura de velas de esa clave obliga a consultar en la próxima lectura
    run(db.upsert("ohlcv", [_candle("ETH/USDT", "5m", 60)], on_conflict="symbol,timeframe,ts"))
    clock["now"] += 1
    got = run(db.select("ohlcv", **q))
    assert got == _direct(db, "ETH/USDT", "5m", 50)


def test_ohlcv_larger_limit_refetches_and_resync(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("SOL/USDT", "1h", i) for i in range(600)]
    base = dict(filters={"symbol": "SOL/USDT", "timeframe": "1h"}, order_by="-ts")
    run(db.select("ohlcv", limit=50, **base))
    big = run(db.select("ohlcv", limit=500, **base))
    assert big == _direct(db, "SOL/USDT", "1h", 500)
    # un relleno hacia atrás aparece tras el resync completo
    db.client.tables["ohlcv"][10]["close"] = -1.0
    clock["now"] += db_mod.OHLCV_RESYNC_SEC + 1
    assert run(db.select("ohlcv", limit=600, **base)) == _direct(db, "SOL/USDT", "1h", 600)


def test_ohlcv_unsupported_queries_go_direct(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("BTC/USDT", "1h", i) for i in range(10)]
    run(db.select("ohlcv", filters={"symbol": "BTC/USDT", "timeframe": "1h"}, order_by="ts", limit=5))
    run(db.select("ohlcv", filters={"symbol": "BTC/USDT"}, order_by="-ts", limit=5))
    assert db._ohlcv_cache == {}


def test_cached_rows_are_copies(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("BTC/USDT", "1h", i) for i in range(10)]
    q = dict(filters={"symbol": "BTC/USDT", "timeframe": "1h"}, order_by="-ts", limit=5)
    rows = run(db.select("ohlcv", **q))
    rows[0]["close"] = "mutado"
    assert run(db.select("ohlcv", **q))[0]["close"] != "mutado"


def test_upsert_without_echo_but_ignore_duplicates_still_returns_inserted():
    db = _db()
    assert run(db.upsert("features", {"symbol": "X", "v": 1}, on_conflict="symbol")) == []
    assert db.client.rows_out == 0
    got = run(db.upsert("scalper_lab_signals", [{"k": 1}], on_conflict="k", ignore_duplicates=True))
    assert got == [{"k": 1}]


def test_config_shared_cache(monkeypatch):
    t = {"now": 5000.0}
    import time as _t
    monkeypatch.setattr(_t, "monotonic", lambda: t["now"])
    config_mod.invalidate_shared_config()
    db = _db()
    db.client.tables["config"] = [{"key": "a", "value": {"x": 1}, "updated_at": "t1"},
                                  {"key": "b", "value": "big" * 100, "updated_at": "t1"}]
    c1 = DBConfig(db); run(c1.refresh())
    assert c1.get("a") == {"x": 1}
    n = len(db.client.calls)
    c2 = DBConfig(db); run(c2.refresh())
    assert len(db.client.calls) == n and c2.get("b") == "big" * 100  # reutiliza sin consultar
    # cambio desde el portal: se detecta por updated_at tras el intervalo de rechequeo
    db.client.tables["config"][0].update(value={"x": 2}, updated_at="t2")
    t["now"] += config_mod.CONFIG_RECHECK_SEC + 1
    c3 = DBConfig(db); run(c3.refresh())
    assert c3.get("a") == {"x": 2}
    # sin cambios: solo se pide (key, updated_at)
    t["now"] += config_mod.CONFIG_RECHECK_SEC + 1
    c4 = DBConfig(db); run(c4.refresh())
    assert db.client.calls[-1][2] == "key,updated_at" and c4.get("a") == {"x": 2}
    # una escritura del propio motor invalida la copia compartida
    run(db.set_config_value("a", {"x": 3}))
    c5 = DBConfig(db); run(c5.refresh())
    assert c5.get("a") == {"x": 3}
    config_mod.invalidate_shared_config()


def test_watching_triggers_fetches_only_new_ids(monkeypatch):
    import src.patterns.trigger_monitor as tm
    t = {"now": 100.0}
    import time as _t
    monkeypatch.setattr(_t, "monotonic", lambda: t["now"])
    tm._watching_cache.update(rows={}, synced=0.0)
    db = _db()
    db.client.tables["pattern_triggers"] = [
        {"id": i, "status": "watching", "symbol": "S", "pattern_name": f"p{i}", "big": "x" * 50} for i in range(5)]
    first = run(tm._watching_triggers(db))
    assert sorted(r["id"] for r in first) == list(range(5))
    db.client.tables["pattern_triggers"][0]["status"] = "triggered"
    db.client.tables["pattern_triggers"].append({"id": 9, "status": "watching", "symbol": "S", "pattern_name": "n",
                                                 "big": "y"})
    t["now"] += 60
    before = db.client.rows_out
    second = run(tm._watching_triggers(db))
    assert sorted(r["id"] for r in second) == [1, 2, 3, 4, 9]
    assert db.client.rows_out - before == 5 + 1  # 5 ids + 1 fila completa nueva
    assert next(r for r in second if r["id"] == 9)["big"] == "y"
    tm._watching_cache.update(rows={}, synced=0.0)


def test_ohlcv_complete_key_growing_past_cap_returns_full_limit(clock):
    # caso del validador: clave "completa" con menos filas que cap, luego limit mayor y el delta supera cap
    db = _db()
    db.client.tables["ohlcv"] = [_candle("AAPL", "1d", i) for i in range(40)]
    base = dict(filters={"symbol": "AAPL", "timeframe": "1d"}, order_by="-ts")
    run(db.select("ohlcv", limit=50, **base))
    db.client.tables["ohlcv"] += [_candle("AAPL", "1d", i) for i in range(40, 78)]
    clock["now"] += 60
    assert run(db.select("ohlcv", limit=100, **base)) == _direct(db, "AAPL", "1d", 100)


def test_ohlcv_backward_backfill_write_forces_full_reload(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("BTC/USDT", "1h", i) for i in range(100, 150)]
    base = dict(filters={"symbol": "BTC/USDT", "timeframe": "1h"}, order_by="-ts")
    run(db.select("ohlcv", limit=200, **base))
    older = [_candle("BTC/USDT", "1h", i) for i in range(0, 100)]
    for r in older:
        r["ts"] = r["ts"].replace("+00:00", "Z")  # formato de la ingesta
    run(db.upsert("ohlcv", older, on_conflict="symbol,timeframe,ts"))
    for r in db.client.tables["ohlcv"]:
        r["ts"] = r["ts"].replace("Z", "+00:00")
    clock["now"] += 1
    assert run(db.select("ohlcv", limit=200, **base)) == _direct(db, "BTC/USDT", "1h", 200)


def test_ohlcv_same_process_write_inside_window_is_seen(clock):
    # validador ronda 2: corrección de una vela intermedia o hueco rellenado por la propia ingesta
    db = _db()
    rows = [_candle("AAPL", "1d", i) for i in range(30) if i != 7]
    db.client.tables["ohlcv"] = rows
    base = dict(filters={"symbol": "AAPL", "timeframe": "1d"}, order_by="-ts")
    run(db.select("ohlcv", limit=50, **base))
    fix = _candle("AAPL", "1d", 5, close=555.0)
    fix["ts"] = fix["ts"].replace("+00:00", "Z")
    run(db.upsert("ohlcv", [fix], on_conflict="symbol,timeframe,ts"))
    db.client.tables["ohlcv"][5]["ts"] = db.client.tables["ohlcv"][5]["ts"].replace("Z", "+00:00")
    clock["now"] += 1
    assert run(db.select("ohlcv", limit=50, **base)) == _direct(db, "AAPL", "1d", 50)
    clock["now"] += 100
    run(db.upsert("ohlcv", [_candle("AAPL", "1d", 7)], on_conflict="symbol,timeframe,ts"))
    clock["now"] += 1
    assert run(db.select("ohlcv", limit=50, **base)) == _direct(db, "AAPL", "1d", 50)


def test_ohlcv_unchanged_window_rewrite_costs_only_delta(clock):
    db = _db()
    db.client.tables["ohlcv"] = [_candle("BTC/USDT", "1h", i) for i in range(500)]
    base = dict(filters={"symbol": "BTC/USDT", "timeframe": "1h"}, order_by="-ts")
    run(db.select("ohlcv", limit=500, **base))
    window = [dict(r) for r in db.client.tables["ohlcv"][-200:]] + [_candle("BTC/USDT", "1h", 500)]
    window[-2]["close"] = 7777.0  # la vela abierta cambió: no debe forzar relectura completa
    run(db.upsert("ohlcv", window, on_conflict="symbol,timeframe,ts"))
    before = db.client.rows_out
    clock["now"] += 1
    assert run(db.select("ohlcv", limit=500, **base)) == _direct(db, "BTC/USDT", "1h", 500)
    assert db.client.rows_out - before == 2


def test_ohlcv_respects_server_max_rows(clock):
    # validador ronda 3: el servidor corta en 1000 filas; limit 1200/2000 debe dar lo mismo que la consulta directa
    db = _db()
    db.client.max_rows = 1000
    db.client.tables["ohlcv"] = [_candle("BTC/USDT", "1h", i) for i in range(1500)]
    base = dict(filters={"symbol": "BTC/USDT", "timeframe": "1h"}, order_by="-ts")
    for h in range(4):
        got = run(db.select("ohlcv", limit=1200, **base))
        assert got == _direct(db, "BTC/USDT", "1h", 1000)
        db.client.tables["ohlcv"].append(_candle("BTC/USDT", "1h", 1500 + h))
        clock["now"] += 3600

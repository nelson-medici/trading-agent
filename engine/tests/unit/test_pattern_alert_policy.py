"""Avisos de patrones: solo con ventaja validada. El registro en sombra (pattern_triggers) no cambia."""
import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.patterns import alert_policy, trigger_monitor
from src.patterns.alert_policy import should_alert

SRC = Path(__file__).resolve().parents[2] / "src"


class FakeDB:
    def __init__(self, candles):
        self.candles = candles
        self.inserts: list[tuple[str, dict]] = []
        self.updates: list[tuple[str, dict, dict]] = []

    async def select(self, table, cols=None, filters=None, order_by=None, limit=None):
        return list(self.candles) if table == "ohlcv" else []

    async def insert(self, table, row):
        self.inserts.append((table, row))

    async def update(self, table, values, where):
        self.updates.append((table, values, where))


def _candles(n=30, last_close=110.0):
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(n):
        c = last_close if i == n - 1 else 100.0
        rows.append({"ts": (t0 + timedelta(hours=i)).isoformat(), "open": 100.0, "high": max(c, 100.5),
                     "low": 99.5, "close": c, "volume": 5000.0 if i == n - 1 else 1000.0})
    return rows


def _trigger(name="Doble Piso", bias="bullish"):
    return {"id": "t1", "symbol": "ZZZ/USDT", "timeframe": "1h", "pattern_name": name, "bias": bias,
            "trigger_type": "breakout_above", "trigger_price": 105.0, "require_volume": True,
            "action": "ALERT_ONLY", "pool": "tactical", "expires_at": None}


def _run(trigger, monkeypatch, validated=None):
    monkeypatch.setattr(alert_policy, "EDGE_VALIDATED", validated or {})
    trigger_monitor._candle_cache.clear()
    db = FakeDB(_candles())
    asyncio.run(trigger_monitor._check_trigger(db, trigger, datetime(2026, 12, 3, tzinfo=timezone.utc)))
    return db


def test_hoy_ningun_patron_tiene_ventaja_validada():
    assert alert_policy.EDGE_VALIDATED == {}
    for name, bias in [("Doble Techo", "bearish"), ("ABCD", "bearish"), ("Hammer", "bullish"), ("FVG Retrace", "bearish")]:
        assert should_alert(name, bias) is False


def test_should_alert_exige_nombre_y_sesgo_exactos(monkeypatch):
    monkeypatch.setattr(alert_policy, "EDGE_VALIDATED", {("Doble Piso", "bullish"): "EXX"})
    assert should_alert("Doble Piso", "bullish") is True
    assert should_alert("Doble Piso", "bearish") is False
    assert should_alert("Doble Techo", "bullish") is False
    assert should_alert(None, "bullish") is False
    assert should_alert("Doble Piso", None) is False


def test_trigger_confirmado_se_registra_pero_no_avisa(monkeypatch):
    db = _run(_trigger(), monkeypatch)
    # la medición en sombra sigue: el trigger pasa a 'triggered' con su hora
    assert len(db.updates) == 1
    table, values, where = db.updates[0]
    assert table == "pattern_triggers" and where == {"id": "t1"}
    assert values["status"] == "triggered" and values["triggered_at"]
    # sin aviso, sin orden, sin decisión
    assert db.inserts == []


def test_trigger_confirmado_avisa_si_el_patron_esta_validado(monkeypatch):
    db = _run(_trigger(), monkeypatch, validated={("Doble Piso", "bullish"): "EXX"})
    assert [t for t, _ in db.inserts] == ["alerts"]
    assert db.inserts[0][1]["category"] == "pattern"
    assert db.updates[0][1]["status"] == "triggered"


def test_trigger_no_confirmado_no_toca_nada(monkeypatch):
    trig = _trigger()
    trig["trigger_price"] = 200.0
    db = _run(trig, monkeypatch)
    assert db.updates == [] and db.inserts == []


@pytest.mark.parametrize("rel", ["patterns/candle_watcher.py", "orchestrator/adaptive_monitor.py"])
def test_los_otros_emisores_pasan_por_la_politica(rel):
    """Todo aviso de categoría 'pattern' en estos módulos está dentro de un `if ... should_alert(...)`."""
    lines = (SRC / rel).read_text(encoding="utf-8").splitlines()
    sites = [i for i, l in enumerate(lines) if '"category": "pattern"' in l]
    assert sites, rel
    for i in sites:
        ins = max(j for j in range(i + 1) if 'db.insert("alerts"' in lines[j])
        indent = len(lines[ins]) - len(lines[ins].lstrip())
        guard = next(j for j in range(ins - 1, -1, -1)
                     if lines[j].strip() and not lines[j].strip().startswith("#")
                     and len(lines[j]) - len(lines[j].lstrip()) < indent)
        assert re.search(r"^\s*if .*should_alert\(", lines[guard]), f"{rel}:{ins + 1} sin política de avisos"

import pytest

from src.orchestrator import jobs
from src.risk import trend_gate
from src.risk.trend_gate import TrendState


def _patch(monkeypatch, ok):
    calls = []

    async def fake(symbol, bars=100):
        calls.append((symbol, bars))
        return TrendState(ok, 1.0, 2.0, bars, "test")

    monkeypatch.setattr(trend_gate, "long_allowed", fake)
    return calls


async def test_blocks_crypto_when_not_ok(monkeypatch):
    calls = _patch(monkeypatch, False)
    t = await jobs._trend_gate_blocks({}, "SOL/USDT", "crypto")
    assert t is not None and not t.ok
    assert calls == [("SOL/USDT", 100)]


async def test_passes_when_ok(monkeypatch):
    _patch(monkeypatch, True)
    assert await jobs._trend_gate_blocks({"trend_gate": {"bars": 50}}, "BTC/USDT", "crypto") is None


async def test_bars_from_config(monkeypatch):
    calls = _patch(monkeypatch, True)
    await jobs._trend_gate_blocks({"trend_gate": {"bars": 50}}, "BTC/USDT", "crypto")
    assert calls == [("BTC/USDT", 50)]


async def test_equities_not_consulted(monkeypatch):
    calls = _patch(monkeypatch, False)
    assert await jobs._trend_gate_blocks({}, "SPY", "equities") is None
    assert calls == []


async def test_disabled_not_consulted(monkeypatch):
    calls = _patch(monkeypatch, False)
    assert await jobs._trend_gate_blocks({"trend_gate": {"enabled": False}}, "SOL/USDT", "crypto") is None
    assert calls == []

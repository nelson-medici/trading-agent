"""El cliente de datos de mercado no debe llevar credenciales (endpoints públicos).

Regresión del incidente 2026-12-04: la key de producción con restricción de IP
dejó al engine sin datos ~50 h cuando el ISP cambió la IP.
"""
import asyncio
from types import SimpleNamespace

import src.data.market_crypto as mc


def _env():
    return SimpleNamespace(binance_api_key="PROD_KEY", binance_api_secret="PROD_SECRET",
                           binance_testnet_api_key="TEST_KEY", binance_testnet_api_secret="TEST_SECRET")


def test_market_data_has_no_production_key(monkeypatch):
    monkeypatch.setattr(mc, "get_env", _env)
    monkeypatch.setattr(mc, "get_db", lambda: None)
    md = mc.CryptoMarketData()
    try:
        assert not md.exchange.apiKey
        assert not md.exchange.secret
    finally:
        asyncio.run(md.close())


def test_testnet_keeps_testnet_key(monkeypatch):
    monkeypatch.setattr(mc, "get_env", _env)
    monkeypatch.setattr(mc, "get_db", lambda: None)
    md = mc.CryptoMarketData(use_testnet=True)
    try:
        assert md.exchange.apiKey == "TEST_KEY"
    finally:
        asyncio.run(md.close())


def test_market_data_module_calls_no_private_endpoints():
    src = open(mc.__file__, encoding="utf-8").read()
    for private in ("fetch_balance", "create_order", "cancel_order", "fetch_my_trades", "withdraw"):
        assert private not in src


def test_market_data_loads_only_spot_markets(monkeypatch):
    """Regresión 2026-12-09: load_markets pedía dapi (COIN-M) y su timeout mataba las velas spot."""
    monkeypatch.setattr(mc, "get_env", _env)
    monkeypatch.setattr(mc, "get_db", lambda: None)
    md = mc.CryptoMarketData()
    try:
        assert md.exchange.options["fetchMarkets"]["types"] == ["spot"]
        assert md.exchange.timeout >= 20000
    finally:
        asyncio.run(md.close())


def test_fetch_ohlcv_retries_transient_timeout(monkeypatch):
    monkeypatch.setattr(mc, "get_env", _env)
    monkeypatch.setattr(mc, "get_db", lambda: None)
    md = mc.CryptoMarketData()
    calls = {"n": 0}

    async def fake(symbol, tf, limit=None, since=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise mc.ccxt.RequestTimeout("binance GET dapi")
        return [[1700000000000, 1, 2, 0.5, 1.5, 10]]

    async def nosync():
        return None

    async def run():
        try:
            md.exchange.fetch_ohlcv = fake
            md._ensure_time_sync = nosync
            return await md.fetch_ohlcv("BTC/USDT", "5m", 1)
        finally:
            await md.close()

    rows = asyncio.run(run())
    assert calls["n"] == 3 and len(rows) == 1 and rows[0]["close"] == 1.5

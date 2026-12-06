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

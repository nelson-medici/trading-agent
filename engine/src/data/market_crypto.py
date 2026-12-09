"""Ingesta de OHLCV desde Binance via CCXT."""
import ccxt.async_support as ccxt
import asyncio
import time as _time
from datetime import datetime
import structlog
from src.core.db import get_db
from src.core.config import get_env

log = structlog.get_logger()


class CryptoMarketData:
    def __init__(self, use_testnet: bool = False):
        env = get_env()
        self.db = get_db()
        self._time_synced = False
        self._sync_failures = 0
        opts: dict = {
            "enableRateLimit": True,
            "timeout": 20000,  # ms; ccxt default 10s was too tight through some ISPs
            "options": {
                # Solo spot: por defecto ccxt también pide exchangeInfo de COIN-M (dapi) y USD-M
                # en load_markets; si dapi se cuelga, ningún fetch_ohlcv spot funciona (2026-12-09).
                # Los datos de perpetuos usan HTTP directo a fapi (binance_derivatives.py).
                "fetchMarkets": {"types": ["spot"]},
                "adjustForTimeDifference": True,
                "recvWindow": 60000,  # 60s tolerance — generous to avoid timestamp rejections
            },
        }
        if use_testnet:
            opts["apiKey"] = env.binance_testnet_api_key
            opts["secret"] = env.binance_testnet_api_secret
            opts["options"]["defaultType"] = "spot"
            self.exchange = ccxt.binance(opts)
            self.exchange.set_sandbox_mode(True)
        else:
            # Market data (OHLCV, ticker, order book) is public on Binance: no API key.
            # Attaching the IP-restricted production key made all data fetches fail with
            # -2015 whenever the ISP rotated the IP (engine blind 2026-12-04 14:58 UTC → 12-06).
            # Keys belong only to the broker/execution layer.
            self.exchange = ccxt.binance(opts)

    async def _ensure_time_sync(self) -> None:
        """Sync local clock offset with Binance server. Retries on failure."""
        if self._time_synced and self._sync_failures == 0:
            return
        try:
            await self.exchange.load_time_difference()
            diff = getattr(self.exchange, 'options', {}).get('timeDifference', 0)
            log.debug("binance_time_synced", offset_ms=diff)
            self._time_synced = True
            self._sync_failures = 0
        except Exception as e:
            self._sync_failures += 1
            log.warning("binance_time_sync_failed", error=str(e), attempts=self._sync_failures)
            # Force re-sync next call
            self._time_synced = False

    async def close(self):
        await self.exchange.close()

    async def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 500,
        since: int | None = None,
    ) -> list[dict]:
        """`since` (opcional, ms epoch UTC): primera vela a pedir. Sin él, el comportamiento es el de siempre."""
        try:
            await self._ensure_time_sync()
            ohlcv = await self._fetch_with_retry(symbol, timeframe, limit, since)
            return [
                {
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "ts": datetime.utcfromtimestamp(row[0] / 1000).isoformat() + "Z",
                    "open": row[1],
                    "high": row[2],
                    "low": row[3],
                    "close": row[4],
                    "volume": row[5],
                }
                for row in ohlcv
            ]
        except Exception as e:
            error_str = str(e)
            # kind = clase de la excepción: el texto de ccxt en cortes de red es solo "binance GET <url>"
            log.error("fetch_ohlcv_failed", symbol=symbol, timeframe=timeframe, kind=type(e).__name__, error=error_str)
            # Detect IP/API key error and alert user
            if "-2015" in error_str or "Invalid API-key" in error_str:
                await self._alert_ip_change(error_str)
            return []

    async def _fetch_with_retry(self, symbol, timeframe, limit, since, attempts: int = 3):
        """Reintenta solo fallos transitorios de red (timeout / network) con backoff corto."""
        for i in range(attempts):
            try:
                if since is None:
                    return await self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
                return await self.exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
            except (ccxt.RequestTimeout, ccxt.NetworkError) as e:
                if i == attempts - 1:
                    raise
                log.warning("fetch_ohlcv_retry", symbol=symbol, timeframe=timeframe,
                            attempt=i + 1, kind=type(e).__name__)
                await asyncio.sleep(0.5 * (i + 1))

    async def _alert_ip_change(self, error: str) -> None:
        """Send alert when Binance rejects API key (usually IP change)."""
        try:
            # Check current public IP
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.get("https://api.ipify.org", timeout=aiohttp.ClientTimeout(total=5)) as resp:
                    current_ip = await resp.text()

            # Only alert once per hour
            existing = await self.db.select("alerts", ["id"], {
                "category": "system", "level": "critical",
            })
            recent = [a for a in existing if "IP" in str(a.get("title", ""))]
            if len(recent) > 5:  # don't spam
                return

            await self.db.insert("alerts", {
                "level": "critical",
                "category": "system",
                "title": "⚠️ Binance API key rechazada — IP cambió",
                "message": f"Tu IP actual es {current_ip}. Entrá a Binance → API Management → actualizá la IP autorizada y reiniciá el engine.",
                "metadata": {"current_ip": current_ip, "error": error[:200]},
            })
            log.error("binance_ip_changed", current_ip=current_ip)
        except Exception:
            pass

    async def fetch_ticker(self, symbol: str) -> dict:
        await self._ensure_time_sync()
        return await self.exchange.fetch_ticker(symbol)

    async def fetch_orderbook(self, symbol: str, limit: int = 20) -> dict:
        await self._ensure_time_sync()
        return await self.exchange.fetch_order_book(symbol, limit=limit)

    async def bid_ask_spread(self, symbol: str) -> float:
        ob = await self.fetch_orderbook(symbol, limit=5)
        bid = ob["bids"][0][0] if ob["bids"] else 0
        ask = ob["asks"][0][0] if ob["asks"] else 0
        if bid == 0 or ask == 0:
            return 0.01
        return (ask - bid) / ((ask + bid) / 2)

    async def ingest_universe(
        self,
        symbols: list[str],
        timeframe: str = "1h",
        limit: int = 500,
    ) -> int:
        total = 0
        for symbol in symbols:
            rows = await self.fetch_ohlcv(symbol, timeframe, limit)
            if rows:
                await self.db.upsert("ohlcv", rows, on_conflict="symbol,timeframe,ts")
                total += len(rows)
                log.debug("ohlcv_ingested", symbol=symbol, rows=len(rows))
        return total

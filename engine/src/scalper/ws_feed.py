"""
Binance WebSocket feed para datos de scalping en tiempo real.

Mantiene streams de klines (velas) y trades para los símbolos que
tienen sesiones activas. Los datos llegan cada ~1s en vez de pollear
cada 15s — reacción 15× más rápida a breakouts.

Uso:
    feed = ScalperFeed()
    await feed.start(["BTC/USDT", "ETH/USDT"], timeframe="1m")

    # En cada tick del scalper:
    df = feed.get_candles("BTC/USDT")  # instantáneo, sin API call
    bid, ask = feed.get_quote("BTC/USDT")

    await feed.stop()
"""
import asyncio
import json
import time
from datetime import datetime, timezone
from collections import defaultdict
import pandas as pd
import structlog

log = structlog.get_logger()

# Binance WebSocket base URL
WS_BASE = "wss://stream.binance.com:9443/ws"
MULTI_STREAM = "wss://stream.binance.com:9443/stream"


class ScalperFeed:
    """Real-time data feed via Binance WebSocket."""

    def __init__(self):
        self._candles: dict[str, pd.DataFrame] = {}  # symbol → DataFrame of candles
        self._quotes: dict[str, tuple[float, float]] = {}  # symbol → (bid, ask)
        self._last_trade: dict[str, dict] = {}  # symbol → last trade info
        self._tasks: list[asyncio.Task] = []
        self._ws = None
        self._running = False
        self._symbols: list[str] = []
        self._timeframe = "1m"
        self._initialized: set[str] = set()  # symbols with historical data loaded

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self, symbols: list[str], timeframe: str = "1m") -> None:
        """Start WebSocket streams for the given symbols."""
        if self._running:
            # Check if we need to add new symbols
            new_symbols = [s for s in symbols if s not in self._symbols]
            if not new_symbols:
                return
            await self.stop()

        self._symbols = list(set(symbols))
        self._timeframe = timeframe
        self._running = True

        # First, load historical candles via REST (need a base to build on)
        await self._load_historical()

        # Then start WebSocket for real-time updates
        task = asyncio.create_task(self._run_ws())
        self._tasks.append(task)
        log.info("scalper_feed_started", symbols=self._symbols, timeframe=timeframe)

    async def stop(self) -> None:
        """Stop all WebSocket streams."""
        self._running = False
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        log.info("scalper_feed_stopped")

    def get_candles(self, symbol: str) -> pd.DataFrame | None:
        """Get the latest candles for a symbol (instantaneous, no API call)."""
        return self._candles.get(symbol)

    def get_quote(self, symbol: str) -> tuple[float, float]:
        """Get the latest bid/ask for a symbol."""
        return self._quotes.get(symbol, (0.0, 0.0))

    def has_data(self, symbol: str) -> bool:
        """Check if we have data for a symbol."""
        return symbol in self._initialized

    async def _load_historical(self) -> None:
        """Load historical candles via REST API to bootstrap the feed."""
        try:
            from src.data.market_crypto import CryptoMarketData
            md = CryptoMarketData()
            try:
                for symbol in self._symbols:
                    rows = await md.fetch_ohlcv(symbol, self._timeframe, 200)
                    if rows:
                        df = pd.DataFrame(rows)
                        df["ts"] = pd.to_datetime(df["ts"], utc=True)
                        for c in ("open", "high", "low", "close", "volume"):
                            df[c] = pd.to_numeric(df[c])
                        self._candles[symbol] = df.sort_values("ts").reset_index(drop=True)
                        self._initialized.add(symbol)
                        # Set initial quote from last candle
                        last = df.iloc[-1]
                        self._quotes[symbol] = (float(last["close"]), float(last["close"]))
                        log.info("feed_historical_loaded", symbol=symbol, candles=len(df))
            finally:
                await md.close()
        except Exception as e:
            log.error("feed_historical_failed", error=str(e))

    async def _run_ws(self) -> None:
        """Main WebSocket loop — connects, subscribes, processes messages."""
        import aiohttp

        while self._running:
            try:
                # Build stream names
                streams = []
                for symbol in self._symbols:
                    binance_sym = symbol.replace("/", "").lower()
                    streams.append(f"{binance_sym}@kline_{self._timeframe}")
                    streams.append(f"{binance_sym}@bookTicker")  # best bid/ask

                url = f"{MULTI_STREAM}?streams={'/'.join(streams)}"

                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(url, heartbeat=20) as ws:
                        self._ws = ws
                        log.info("feed_ws_connected", streams=len(streams))

                        async for msg in ws:
                            if not self._running:
                                break
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                try:
                                    data = json.loads(msg.data)
                                    self._process_message(data)
                                except Exception as e:
                                    log.debug("feed_msg_error", error=str(e))
                            elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                                break

            except asyncio.CancelledError:
                break
            except Exception as e:
                log.warning("feed_ws_error", error=str(e))
                if self._running:
                    await asyncio.sleep(5)  # reconnect delay

    def _process_message(self, data: dict) -> None:
        """Process a WebSocket message (kline or bookTicker)."""
        stream = data.get("stream", "")
        payload = data.get("data", {})

        if "@kline_" in stream:
            self._process_kline(payload)
        elif "@bookTicker" in stream:
            self._process_book_ticker(payload)

    def _process_kline(self, data: dict) -> None:
        """Process a kline (candlestick) update."""
        k = data.get("k", {})
        if not k:
            return

        raw_symbol = k.get("s", "")  # e.g., "BTCUSDT"
        # Convert back to our format
        symbol = self._raw_to_symbol(raw_symbol)
        if not symbol or symbol not in self._candles:
            return

        ts = pd.Timestamp(k["t"], unit="ms", tz="UTC")
        candle = {
            "symbol": symbol,
            "timeframe": self._timeframe,
            "ts": ts,
            "open": float(k["o"]),
            "high": float(k["h"]),
            "low": float(k["l"]),
            "close": float(k["c"]),
            "volume": float(k["v"]),
        }

        df = self._candles[symbol]
        is_closed = k.get("x", False)  # candle is closed/final

        # Update or append the candle
        mask = df["ts"] == ts
        if mask.any():
            # Update existing candle
            idx = df[mask].index[0]
            for col in ("open", "high", "low", "close", "volume"):
                df.at[idx, col] = candle[col]
        else:
            # New candle — append and trim old ones
            new_row = pd.DataFrame([candle])
            self._candles[symbol] = pd.concat([df, new_row], ignore_index=True).tail(400)

        # Update quote from kline close
        self._quotes[symbol] = (float(k["c"]), float(k["c"]))

    def _process_book_ticker(self, data: dict) -> None:
        """Process best bid/ask update."""
        raw_symbol = data.get("s", "")
        symbol = self._raw_to_symbol(raw_symbol)
        if not symbol:
            return

        bid = float(data.get("b", 0))
        ask = float(data.get("a", 0))
        if bid > 0 and ask > 0:
            self._quotes[symbol] = (bid, ask)

    def _raw_to_symbol(self, raw: str) -> str | None:
        """Convert 'BTCUSDT' → 'BTC/USDT'."""
        for symbol in self._symbols:
            if symbol.replace("/", "") == raw:
                return symbol
        return None


# ── Singleton feed instance ──
_feed: ScalperFeed | None = None


def get_feed() -> ScalperFeed:
    global _feed
    if _feed is None:
        _feed = ScalperFeed()
    return _feed


class RealtimeMarket:
    """
    Drop-in replacement for BinanceMarket that uses WebSocket feed.
    Falls back to REST if WebSocket data isn't available.
    """

    def __init__(self, feed: ScalperFeed, fallback: 'BinanceMarket'):
        self.feed = feed
        self.fallback = fallback

    async def fetch_candles(self, symbol: str, limit: int = 360, timeframe: str = "1m") -> pd.DataFrame:
        # Use WebSocket data if available and timeframe matches
        if self.feed.is_running and self.feed.has_data(symbol) and timeframe == self.feed._timeframe:
            df = self.feed.get_candles(symbol)
            if df is not None and len(df) >= 30:
                return df.tail(limit)

        # Fallback to REST
        return await self.fallback.fetch_candles(symbol, limit, timeframe)

    async def fetch_quote(self, symbol: str) -> tuple[float, float]:
        # Use WebSocket quote if available (much fresher)
        if self.feed.is_running and self.feed.has_data(symbol):
            bid, ask = self.feed.get_quote(symbol)
            if bid > 0 and ask > 0:
                return bid, ask

        # Fallback to REST
        return await self.fallback.fetch_quote(symbol)

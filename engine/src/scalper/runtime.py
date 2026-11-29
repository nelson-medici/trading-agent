"""Adaptadores reales (Supabase + Binance) para el scalper y entry points de los jobs."""
from datetime import datetime
import pandas as pd
import structlog

log = structlog.get_logger()

_market = None
_realtime_market = None  # WebSocket-backed market wrapper


class SupabaseStore:
    def __init__(self):
        from src.core.db import get_db
        self.db = get_db()
        self.c = self.db.client

    async def live_session(self) -> dict | None:
        ss = await self.live_sessions()
        return ss[0] if ss else None

    async def live_sessions(self, limit: int = 5) -> list[dict]:
        r = (self.c.table("scalper_sessions").select("*").in_("status", ["requested", "active"])
             .order("requested_at", desc=True).limit(limit).execute())
        return r.data or []

    async def update_session(self, sid: str, data: dict) -> None:
        await self.db.update("scalper_sessions", data, {"id": sid})

    async def open_trade(self, sid: str) -> dict | None:
        rows = await self.db.select("scalper_trades", filters={"session_id": sid, "status": "open"}, limit=1)
        return rows[0] if rows else None

    async def insert_trade(self, data: dict) -> dict:
        return await self.db.insert("scalper_trades", data)

    async def update_trade(self, tid: str, data: dict) -> None:
        await self.db.update("scalper_trades", data, {"id": tid})

    async def insert_ledger_trade(self, data: dict) -> None:
        await self.db.insert("trades", data)

    async def insert_alert(self, level: str, category: str, title: str, message: str, metadata: dict) -> None:
        await self.db.insert("alerts", {
            "level": level, "category": category, "title": title, "message": message, "metadata": metadata,
        })

    async def kill_active(self) -> bool:
        rows = await self.db.select("kill_switch", ["active"], {"id": 1})
        return bool(rows and rows[0]["active"])

    async def pool_cash(self, pool: str) -> float:
        rows = await self.db.select("equity_snapshots", ["cash_usd"], {"pool": pool}, order_by="-ts", limit=1)
        return float(rows[0]["cash_usd"]) if rows else 0.0

    async def config(self) -> dict:
        return await self.db.get_config_value("scalper.config") or {}

    async def upsert_scan(self, row: dict) -> None:
        await self.db.upsert("scalper_scan", row, on_conflict="symbol")

    async def get_scan(self, symbol: str) -> dict | None:
        rows = await self.db.select("scalper_scan", filters={"symbol": symbol}, limit=1)
        return rows[0] if rows else None

    async def last_opportunity_at(self, symbol: str) -> datetime | None:
        rows = await self.db.select("scalper_opportunities", ["detected_at"], {"symbol": symbol},
                                    order_by="-detected_at", limit=1)
        return pd.to_datetime(rows[0]["detected_at"], utc=True).to_pydatetime() if rows else None

    async def insert_opportunity(self, row: dict) -> None:
        await self.db.insert("scalper_opportunities", row)

    async def insert_session(self, row: dict) -> None:
        await self.db.insert("scalper_sessions", row)

    async def sessions_since(self, since: datetime) -> list[dict]:
        r = (self.c.table("scalper_sessions").select("id,auto,status,realized_pnl_usd,ended_at,requested_at")
             .gte("requested_at", since.isoformat()).execute())
        return r.data or []

    async def profit_split(self, source_pool: str, amount: float, session_id: str, symbol: str) -> None:
        """Move profit portion from source pool to savings pool."""
        if amount <= 0:
            return
        # Withdraw from source pool
        await self.db.insert("capital_events", {
            "pool": source_pool, "event_type": "withdrawal", "amount_usd": amount,
            "notes": f"Profit split → savings ({symbol}, session {session_id[:8]})",
        })
        # Deposit to savings pool
        await self.db.insert("capital_events", {
            "pool": "savings", "event_type": "deposit", "amount_usd": amount,
            "notes": f"Profit split ← {source_pool} ({symbol}, session {session_id[:8]})",
        })
        log.info("profit_split_recorded", from_pool=source_pool, amount=round(amount, 4))


class BinanceMarket:
    """Velas en múltiples timeframes y cotización en vivo. Reutiliza una sola conexión CCXT."""

    def __init__(self):
        from src.data.market_crypto import CryptoMarketData
        self.md = CryptoMarketData()

    async def fetch_candles(self, symbol: str, limit: int = 360, timeframe: str = "1m") -> pd.DataFrame:
        rows = await self.md.fetch_ohlcv(symbol, timeframe, limit)
        if not rows:
            raise RuntimeError(f"sin velas 1m para {symbol}")
        return pd.DataFrame(rows)

    async def fetch_quote(self, symbol: str) -> tuple[float, float]:
        t = await self.md.fetch_ticker(symbol)
        bid, ask = float(t.get("bid") or 0), float(t.get("ask") or 0)
        if bid <= 0 or ask <= 0:
            last = float(t.get("last") or 0)
            bid = bid or last
            ask = ask or last
        return bid, ask


_market_fail_count = 0

def _get_market() -> BinanceMarket:
    global _market, _market_fail_count
    if _market is None or _market_fail_count >= 5:
        if _market is not None:
            log.warning("scalper_market_reconnect", fail_count=_market_fail_count)
        _market = BinanceMarket()
        _market_fail_count = 0
    return _market

def _mark_market_fail():
    global _market_fail_count
    _market_fail_count += 1

def _mark_market_ok():
    global _market_fail_count
    _market_fail_count = 0


async def _get_realtime_market(sessions: list[dict]) -> 'BinanceMarket | RealtimeMarket':
    """Get a WebSocket-backed market if possible, falling back to REST."""
    global _realtime_market
    try:
        from src.scalper.ws_feed import get_feed, RealtimeMarket
        feed = get_feed()
        symbols = list({s["symbol"] for s in sessions if s.get("symbol")})
        if symbols:
            # Determine timeframe from first session's params
            tf = "1m"
            for s in sessions:
                p = s.get("params") or {}
                if p.get("timeframe"):
                    tf = p["timeframe"]
                    break
            # Start/update feed if needed
            if not feed.is_running or set(symbols) != set(feed._symbols):
                await feed.start(symbols, timeframe=tf)
                log.info("realtime_market_started", symbols=symbols, tf=tf)

            base_market = _get_market()
            _realtime_market = RealtimeMarket(feed, base_market)
            return _realtime_market
    except Exception as e:
        log.debug("realtime_market_fallback", error=str(e))
    return _get_market()


async def _stop_feed_if_idle() -> None:
    """Stop the WebSocket feed when no sessions are active."""
    try:
        from src.scalper.ws_feed import get_feed
        feed = get_feed()
        if feed.is_running:
            await feed.stop()
            log.info("realtime_feed_stopped_idle")
    except Exception:
        pass


async def run_tick() -> None:
    from src.scalper.session import tick
    store = SupabaseStore()
    sessions = await store.live_sessions()
    if not sessions:
        await _stop_feed_if_idle()
        return  # camino barato: sin sesiones no se toca el exchange
    market = await _get_realtime_market(sessions)
    for sess in sessions:
        await tick(store, market, sess=sess)


async def run_scan() -> None:
    from src.scalper.detector import scan
    await scan(SupabaseStore(), _get_market())

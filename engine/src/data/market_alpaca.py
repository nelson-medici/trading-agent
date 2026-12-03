"""
Velas intradía de acciones y ETFs desde Alpaca Market Data (REST v2, feed IEX gratuito).

Por qué Alpaca y no Yahoo para intradía: Yahoo alinea las velas de 1h al open (14:30 UTC), tiene
rate limits agresivos en 1m/5m y no garantiza latencia. Alpaca entrega velas de 1m/5m en tiempo
real desde IEX con las mismas claves que ya usamos para el broker paper. Sin costo en el plan
gratuito. Solo lectura: este módulo no envía órdenes.

Las velas se guardan en la tabla `ohlcv` con el mismo formato que Yahoo (symbol, timeframe, ts
= apertura de la vela en UTC), así las estrategias no distinguen la fuente.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import structlog

from src.core.config import get_env
from src.core.db import get_db

log = structlog.get_logger()

DATA_URL = "https://data.alpaca.markets"
TRADING_PAPER_URL = "https://paper-api.alpaca.markets"

TF_MAP = {"1m": "1Min", "5m": "5Min", "15m": "15Min", "1h": "1Hour", "1d": "1Day"}
TF_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "1d": 1440}


class AlpacaMarketData:
    def __init__(self, feed: str = "iex"):
        env = get_env()
        key, secret = env.alpaca_api_key, env.alpaca_api_secret
        if not key or not secret:
            raise RuntimeError("ALPACA_API_KEY / ALPACA_API_SECRET no configuradas en .env")
        headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "accept": "application/json"}
        self.feed = feed
        self.db = get_db()
        self.data = httpx.AsyncClient(base_url=DATA_URL, headers=headers, timeout=20.0)
        # El reloj de mercado vive en la API de trading; el host paper sirve igual para consultarlo.
        self.trading = httpx.AsyncClient(base_url=TRADING_PAPER_URL, headers=headers, timeout=10.0)

    async def close(self) -> None:
        await self.data.aclose()
        await self.trading.aclose()

    # ── reloj de mercado ──
    async def clock(self) -> dict:
        """{'is_open': bool, 'next_open': iso, 'next_close': iso, 'timestamp': iso}"""
        r = await self.trading.get("/v2/clock")
        r.raise_for_status()
        return r.json()

    async def market_open(self) -> bool:
        try:
            return bool((await self.clock()).get("is_open"))
        except Exception as e:
            log.warning("alpaca_clock_failed", error=str(e))
            return False

    # ── velas ──
    async def fetch_bars(
        self,
        symbols: list[str],
        timeframe: str = "5m",
        start: datetime | None = None,
        end: datetime | None = None,
        only_closed: bool = True,
    ) -> dict[str, list[dict]]:
        """Velas por símbolo, listas para upsert en `ohlcv`. Pagina hasta agotar."""
        tf = TF_MAP.get(timeframe)
        if tf is None:
            raise ValueError(f"timeframe no soportado: {timeframe}")
        now = datetime.now(timezone.utc)
        start = start or (now - timedelta(days=2))
        params = {
            "symbols": ",".join(symbols),
            "timeframe": tf,
            "start": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "feed": self.feed,
            "adjustment": "raw",
            "limit": 10000,
            "sort": "asc",
        }
        if end is not None:
            params["end"] = end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

        out: dict[str, list[dict]] = {s: [] for s in symbols}
        minutes = TF_MINUTES[timeframe]
        page_token = None
        for _ in range(20):  # tope de páginas por llamada
            if page_token:
                params["page_token"] = page_token
            r = await self.data.get("/v2/stocks/bars", params=params)
            if r.status_code != 200:
                log.error("alpaca_bars_failed", status=r.status_code, body=r.text[:200])
                break
            body = r.json()
            for sym, bars in (body.get("bars") or {}).items():
                for b in bars:
                    ts = datetime.fromisoformat(b["t"].replace("Z", "+00:00"))
                    if only_closed and ts + timedelta(minutes=minutes) > now:
                        continue  # vela en formación
                    out.setdefault(sym, []).append({
                        "symbol": sym,
                        "timeframe": timeframe,
                        "ts": ts.isoformat(),
                        "open": float(b["o"]),
                        "high": float(b["h"]),
                        "low": float(b["l"]),
                        "close": float(b["c"]),
                        "volume": float(b["v"]),
                    })
            page_token = body.get("next_page_token")
            if not page_token:
                break
        return out

    async def ingest(self, symbols: list[str], timeframe: str = "5m", lookback_days: int = 2) -> int:
        start = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        bars = await self.fetch_bars(symbols, timeframe, start=start)
        total = 0
        for sym, rows in bars.items():
            if rows:
                await self.db.upsert("ohlcv", rows, on_conflict="symbol,timeframe,ts")
                total += len(rows)
        log.debug("alpaca_ingested", total=total, symbols=len(symbols), tf=timeframe)
        return total

    async def fetch_ticker(self, symbol: str) -> dict:
        """Último trade (IEX)."""
        try:
            r = await self.data.get(f"/v2/stocks/{symbol}/trades/latest", params={"feed": self.feed})
            r.raise_for_status()
            return {"last": float(r.json()["trade"]["p"])}
        except Exception as e:
            log.warning("alpaca_latest_trade_failed", symbol=symbol, error=str(e))
            return {"last": 0.0}

"""
Broker Alpaca para acciones y ETFs de EE.UU. (REST v2, sin SDK).

Paper y real usan la misma API; solo cambia el host:
  paper: https://paper-api.alpaca.markets   (dinero simulado, claves de la cuenta paper)
  live : https://api.alpaca.markets

Decisiones de diseño
  - Órdenes a MERCADO. Es lo único que Alpaca acepta para cantidades fraccionarias, y con $25 por
    operación casi toda compra es fraccionaria. Los activos del universo (SPY, AAPL, NVDA…) tienen
    spreads de centavos, así que el costo de mercado vs. límite es despreciable.
  - Solo con el mercado abierto. Fuera de horario la orden quedaría en cola hasta la apertura y la
    posición nacería a un precio distinto del que motivó la decisión: se rechaza y el pool vuelve a
    evaluar en la próxima vuelta.
  - Tras enviar, se espera el fill unos segundos (una orden a mercado en horario llena en < 1 s).
    Si no llegó, se devuelve SUBMITTED con el id para reconciliar.
  - Comisión 0 (Alpaca no cobra en acciones); quedan las tasas regulatorias de venta (centavos).
"""
from __future__ import annotations

import asyncio
from typing import Optional

import httpx
import structlog

from src.core.config import get_env
from src.execution.broker_base import BrokerBase

log = structlog.get_logger()

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
FILL_WAIT_SEC = 8.0


class AlpacaBroker(BrokerBase):
    def __init__(self, paper: bool = True):
        env = get_env()
        self.paper = paper
        key, secret = env.alpaca_api_key, env.alpaca_api_secret
        if not key or not secret:
            raise RuntimeError("ALPACA_API_KEY / ALPACA_API_SECRET no configuradas en .env")
        self.http = httpx.AsyncClient(
            base_url=PAPER_URL if paper else LIVE_URL,
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "accept": "application/json"},
            timeout=15.0,
        )

    # ── helpers ──
    @staticmethod
    def _map_state(status: str) -> str:
        return {
            "filled": "FILLED",
            "partially_filled": "SUBMITTED",
            "new": "SUBMITTED", "accepted": "SUBMITTED", "pending_new": "SUBMITTED",
            "accepted_for_bidding": "SUBMITTED", "held": "SUBMITTED",
            "canceled": "CANCELED", "expired": "CANCELED", "replaced": "CANCELED",
            "done_for_day": "CANCELED", "pending_cancel": "CANCELED", "pending_replace": "SUBMITTED",
            "rejected": "REJECTED", "suspended": "REJECTED", "stopped": "REJECTED",
        }.get(status, "UNKNOWN")

    @staticmethod
    def _fmt(order: dict) -> dict:
        filled = float(order.get("filled_qty") or 0)
        avg = order.get("filled_avg_price")
        return {
            "broker_id": order["id"],
            "client_order_id": order.get("client_order_id"),
            "state": AlpacaBroker._map_state(order.get("status", "")),
            "filled_units": filled,
            "avg_fill_price": float(avg) if avg else None,
            "commission": 0.0,
            "raw_status": order.get("status"),
        }

    async def market_open(self) -> bool:
        r = await self.http.get("/v2/clock")
        r.raise_for_status()
        return bool(r.json().get("is_open"))

    # ── BrokerBase ──
    async def place_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: str,
        size: float,
        limit_price: Optional[float] = None,
    ) -> dict:
        try:
            if not await self.market_open():
                return {"state": "REJECTED", "error": "market closed", "reason": "market closed"}
            body = {
                "symbol": symbol,
                "qty": f"{size:.9f}".rstrip("0").rstrip("."),
                "side": side.lower(),
                "type": "market",
                "time_in_force": "day",
                "client_order_id": client_order_id[:48],
            }
            r = await self.http.post("/v2/orders", json=body)
            if r.status_code >= 400:
                msg = r.text[:300]
                log.error("alpaca_order_rejected", symbol=symbol, side=side, status=r.status_code, error=msg)
                return {"state": "REJECTED", "error": msg, "reason": msg}
            order = r.json()
            # esperar el fill
            deadline = asyncio.get_event_loop().time() + FILL_WAIT_SEC
            while self._map_state(order.get("status", "")) == "SUBMITTED" and asyncio.get_event_loop().time() < deadline:
                await asyncio.sleep(0.5)
                order = await self._get_order(order["id"])
            out = self._fmt(order)
            log.info("alpaca_order", symbol=symbol, side=side, state=out["state"], raw=out["raw_status"],
                     filled=out["filled_units"], price=out["avg_fill_price"], paper=self.paper)
            return out
        except Exception as e:
            log.error("alpaca_order_failed", symbol=symbol, side=side, error=str(e))
            return {"state": "FAILED", "error": str(e)}

    async def _get_order(self, broker_order_id: str) -> dict:
        r = await self.http.get(f"/v2/orders/{broker_order_id}")
        r.raise_for_status()
        return r.json()

    async def get_order_state(self, broker_order_id: str) -> dict:
        return self._fmt(await self._get_order(broker_order_id))

    async def cancel_order(self, broker_order_id: str) -> dict:
        r = await self.http.delete(f"/v2/orders/{broker_order_id}")
        return {"state": "CANCELED" if r.status_code in (200, 204) else "UNKNOWN", "status_code": r.status_code}

    async def get_balance(self) -> dict:
        acct, pos = await asyncio.gather(self.http.get("/v2/account"), self.http.get("/v2/positions"))
        acct.raise_for_status(); pos.raise_for_status()
        a = acct.json()
        return {
            "cash_usd": float(a.get("cash") or 0),
            "buying_power_usd": float(a.get("buying_power") or 0),
            "equity_usd": float(a.get("equity") or 0),
            "holdings": {p["symbol"]: float(p["qty"]) for p in pos.json()},
            "account_status": a.get("status"),
        }

    async def close(self) -> None:
        await self.http.aclose()

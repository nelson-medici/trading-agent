"""
Grabador de libro de órdenes, flujo de operaciones y liquidaciones (experimento de micro-estructura).

Para qué: el estudio de anticipación mostró que con velas de 1h el SENTIDO del próximo movimiento no
es anticipable. La hipótesis que queda por probar es que sí lo sea en horizontes de segundos a minutos
a partir del desbalance del libro y del flujo agresivo. Ese dato no se puede bajar del histórico de
Binance: hay que grabarlo en vivo. Este proceso lo graba; el análisis se hace después con lo grabado.

Qué guarda (una fila por símbolo por segundo, en CSV por día):
  precio y tamaño en la punta, spread, microprecio, desbalance del libro a 1/5/10/20 niveles,
  profundidad en USD de cada lado, y el flujo del segundo (cantidad comprada/vendida por agresores,
  número de operaciones, precio medio). Aparte, cada liquidación de futuros.

Corre como proceso separado del engine (el engine bloquea su loop con llamadas a la base y perdería
mensajes). No usa la base ni credenciales: solo datos públicos.

Uso (desde engine/):
    poetry run python -m src.research.book_recorder
    poetry run python -m src.research.book_recorder --symbols BTC/USDT ETH/USDT --out data/book

Espacio: ~10 MB por símbolo por día mientras se escribe; al cambiar el día se comprime (~3 MB).

E17 (2026-12-07, preregistro engine/docs/prereg-e17-microestructura-20261207.md):
  - `_funding/`: cada 60 s, precio mark/índice, funding y open interest de futuros USDT-M (REST público).
  - `_heartbeat.json`: estado cada 30 s; launch-engine.ps1 lo lee para lanzar el grabador si no corre y el job
    `recorder_health` del engine avisa en `alerts` (category research) si se detiene.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import shutil
import signal
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

SPOT_HOSTS = ["wss://stream.binance.com:9443", "wss://data-stream.binance.vision"]
FUTURES_WS = "wss://fstream.binance.com/ws/!forceOrder@arr"
FUTURES_REST = "https://fapi.binance.com"
HEARTBEAT_FILE = "_heartbeat.json"
FUNDING_EVERY_S = 60
HEARTBEAT_EVERY_S = 30
DEFAULT_SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "BNB/USDT"]

BOOK_COLS = ["ts", "bid", "ask", "spread_bps", "microprice", "bid_qty1", "ask_qty1", "imb1", "imb5", "imb10", "imb20",
             "bid_usd20", "ask_usd20", "buy_qty", "sell_qty", "buy_n", "sell_n", "trade_vwap", "last_px", "book_age_ms"]
LIQ_COLS = ["ts_ms", "symbol", "side", "price", "avg_price", "qty", "usd"]
FUND_COLS = ["ts", "symbol", "mark_price", "index_price", "funding_rate", "next_funding_ms", "open_interest"]


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} [recorder] {msg}", flush=True)


class DailyCsv:
    """CSV que rota por día UTC y comprime el día anterior al rotar."""

    def __init__(self, folder: Path, header: list[str]):
        self.folder, self.header = folder, header
        self.day: str | None = None
        self.fh = None
        folder.mkdir(parents=True, exist_ok=True)

    def write(self, ts: float, row: list) -> None:
        day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        if day != self.day:
            self._rotate(day)
        self.fh.write(",".join("" if v is None else str(v) for v in row) + "\n")

    def _rotate(self, day: str) -> None:
        prev = self.folder / f"{self.day}.csv" if self.day else None
        if self.fh:
            self.fh.close()
        path = self.folder / f"{day}.csv"
        new = not path.exists()
        self.fh = open(path, "a", buffering=1024 * 64)
        if new:
            self.fh.write(",".join(self.header) + "\n")
        self.day = day
        if prev and prev.exists():
            asyncio.get_running_loop().run_in_executor(None, _gzip_file, prev)

    def flush(self) -> None:
        if self.fh:
            self.fh.flush()

    def close(self) -> None:
        if self.fh:
            self.fh.close()
            self.fh = None


def _gzip_file(path: Path) -> None:
    try:
        with open(path, "rb") as src, gzip.open(str(path) + ".gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
        path.unlink()
    except Exception as e:  # el dato crudo queda en disco si la compresión falla
        log(f"no se pudo comprimir {path.name}: {e}")


class SymbolState:
    __slots__ = ("bids", "asks", "book_ts", "buy_qty", "sell_qty", "buy_n", "sell_n", "notional", "last_px")

    def __init__(self):
        self.bids: list | None = None
        self.asks: list | None = None
        self.book_ts = 0.0
        self.last_px: float | None = None
        self.reset_flow()

    def reset_flow(self) -> None:
        self.buy_qty = self.sell_qty = self.notional = 0.0
        self.buy_n = self.sell_n = 0


def _imbalance(bids: list, asks: list, n: int) -> float | None:
    b = sum(q for _, q in bids[:n]); a = sum(q for _, q in asks[:n])
    return round((b - a) / (b + a), 4) if b + a > 0 else None


def snapshot_row(ts: int, st: SymbolState, now: float) -> list | None:
    """Fila del segundo `ts` a partir del último libro recibido y del flujo acumulado."""
    if not st.bids or not st.asks:
        return None
    (bid, bq), (ask, aq) = st.bids[0], st.asks[0]
    mid = (bid + ask) / 2
    total_q = st.buy_qty + st.sell_qty
    return [
        ts, bid, ask, round((ask - bid) / mid * 1e4, 3),
        round((bid * aq + ask * bq) / (bq + aq), 8) if bq + aq > 0 else mid,   # microprecio: se inclina hacia el lado con menos tamaño
        bq, aq, _imbalance(st.bids, st.asks, 1), _imbalance(st.bids, st.asks, 5),
        _imbalance(st.bids, st.asks, 10), _imbalance(st.bids, st.asks, 20),
        round(sum(p * q for p, q in st.bids), 0), round(sum(p * q for p, q in st.asks), 0),
        round(st.buy_qty, 8), round(st.sell_qty, 8), st.buy_n, st.sell_n,
        round(st.notional / total_q, 8) if total_q > 0 else None, st.last_px,
        int((now - st.book_ts) * 1000),
    ]


def funding_rows(ts: int, premium: list | dict, oi: dict, keys: list[str]) -> list[list]:
    """Filas de `_funding` a partir de /fapi/v1/premiumIndex (lista o dict) y {símbolo: open interest}.
    Solo los símbolos pedidos; si un símbolo no tiene premium no se escribe fila."""
    items = premium if isinstance(premium, list) else [premium]
    by_sym = {str(it.get("symbol", "")).upper(): it for it in items if isinstance(it, dict)}
    rows = []
    for k in keys:
        it = by_sym.get(k)
        if not it:
            continue
        rows.append([ts, k, it.get("markPrice"), it.get("indexPrice"), it.get("lastFundingRate"),
                     it.get("nextFundingTime"), oi.get(k)])
    return rows


def heartbeat_payload(now: float, n_rows: int, n_msgs: int, n_liq: int, n_fund: int, stale: list[str]) -> dict:
    return {"ts": round(now, 1), "iso": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
            "rows": n_rows, "msgs": n_msgs, "liquidations": n_liq, "funding_rows": n_fund, "stale_books": stale}


def write_heartbeat(out: Path, payload: dict) -> None:
    """Escritura atómica (tmp + replace) para que el lector nunca vea un JSON a medias."""
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / (HEARTBEAT_FILE + ".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    tmp.replace(out / HEARTBEAT_FILE)


class Recorder:
    def __init__(self, symbols: list[str], out: Path, spot_hosts: list[str], with_liquidations: bool = True):
        self.symbols = symbols
        self.out = out
        self.spot_hosts = spot_hosts
        self.with_liquidations = with_liquidations
        self.state = {s.replace("/", "").upper(): SymbolState() for s in symbols}
        self.files = {k: DailyCsv(out / k, BOOK_COLS) for k in self.state}
        self.liq_file = DailyCsv(out / "_liquidations", LIQ_COLS)
        self.fund_file = DailyCsv(out / "_funding", FUND_COLS)
        self.stop = asyncio.Event()
        self.n_msgs = self.n_rows = self.n_liq = self.n_fund = 0

    # ── WebSocket spot: libro (20 niveles cada 100 ms) + operaciones agregadas ──
    async def spot_loop(self) -> None:
        streams = "/".join(f"{k.lower()}@depth20@100ms/{k.lower()}@aggTrade" for k in self.state)
        attempt = 0
        while not self.stop.is_set():
            host = self.spot_hosts[attempt % len(self.spot_hosts)]
            try:
                async with aiohttp.ClientSession(trust_env=True) as session:
                    async with session.ws_connect(f"{host}/stream?streams={streams}", heartbeat=20, timeout=15) as ws:
                        log(f"spot conectado a {host} ({len(self.state)} símbolos)")
                        attempt = 0
                        async for msg in ws:
                            if self.stop.is_set():
                                break
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                if msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                                    break
                                continue
                            self._on_spot(json.loads(msg.data))
            except Exception as e:
                log(f"spot desconectado de {host}: {type(e).__name__} {str(e)[:120]}")
            if not self.stop.is_set():
                attempt += 1
                await asyncio.sleep(min(30, 2 ** min(attempt, 5)))

    def _on_spot(self, m: dict) -> None:
        stream, d = m.get("stream", ""), m.get("data") or {}
        st = self.state.get(stream.split("@")[0].upper())
        if st is None:
            return
        self.n_msgs += 1
        if "@depth" in stream:
            st.bids = [(float(p), float(q)) for p, q in d.get("bids", [])]
            st.asks = [(float(p), float(q)) for p, q in d.get("asks", [])]
            st.book_ts = time.time()
        elif "@aggTrade" in stream:
            px, q = float(d["p"]), float(d["q"])
            st.last_px = px
            st.notional += px * q
            if d.get("m"):          # el comprador fue pasivo → el agresor vendió
                st.sell_qty += q; st.sell_n += 1
            else:
                st.buy_qty += q; st.buy_n += 1

    # ── WebSocket futuros: liquidaciones de todos los símbolos ──
    async def liquidation_loop(self) -> None:
        attempt = 0
        while not self.stop.is_set():
            try:
                async with aiohttp.ClientSession(trust_env=True) as session:
                    async with session.ws_connect(FUTURES_WS, heartbeat=20, timeout=15) as ws:
                        log("liquidaciones de futuros conectado")
                        attempt = 0
                        async for msg in ws:
                            if self.stop.is_set():
                                break
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                if msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                                    break
                                continue
                            o = (json.loads(msg.data) or {}).get("o") or {}
                            if not o:
                                continue
                            qty, avg = float(o.get("z") or o.get("q") or 0), float(o.get("ap") or o.get("p") or 0)
                            ts_ms = int(o.get("T") or time.time() * 1000)
                            self.liq_file.write(ts_ms / 1000, [ts_ms, o.get("s"), o.get("S"), o.get("p"), avg, qty, round(qty * avg, 2)])
                            self.n_liq += 1
            except Exception as e:
                if attempt == 0:
                    log(f"liquidaciones no disponible: {type(e).__name__} {str(e)[:100]} (se reintenta en segundo plano)")
            if not self.stop.is_set():
                attempt += 1
                await asyncio.sleep(min(300, 5 * 2 ** min(attempt, 6)))

    # ── Futuros REST: funding, mark/índice y open interest cada 60 s ──
    async def funding_loop(self) -> None:
        keys = list(self.state)
        warned = False
        async with aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=15)) as session:
            while not self.stop.is_set():
                t0 = time.time()
                try:
                    async with session.get(f"{FUTURES_REST}/fapi/v1/premiumIndex") as r:
                        if r.status != 200:
                            raise RuntimeError(f"premiumIndex HTTP {r.status}")
                        premium = await r.json()
                    oi = {}
                    for k in keys:
                        try:
                            async with session.get(f"{FUTURES_REST}/fapi/v1/openInterest", params={"symbol": k}) as r:
                                if r.status == 200:
                                    oi[k] = (await r.json()).get("openInterest")
                        except Exception:
                            pass
                    for row in funding_rows(int(t0), premium, oi, keys):
                        self.fund_file.write(t0, row)
                        self.n_fund += 1
                    warned = False
                except Exception as e:
                    if not warned:
                        log(f"funding no disponible: {type(e).__name__} {str(e)[:100]} (se reintenta)")
                        warned = True
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=max(1.0, FUNDING_EVERY_S - (time.time() - t0)))
                except asyncio.TimeoutError:
                    pass

    # ── Una fila por símbolo por segundo ──
    async def sampler_loop(self) -> None:
        try:   # heartbeat inmediato: evita que launch-engine.ps1 lance un segundo grabador en los primeros 30 s
            write_heartbeat(self.out, heartbeat_payload(time.time(), 0, 0, 0, 0, []))
        except Exception as e:
            log(f"no se pudo escribir el heartbeat: {e}")
        nxt = int(time.time()) + 1
        last_flush = last_report = last_hb = time.time()
        while not self.stop.is_set():
            await asyncio.sleep(max(0.0, nxt - time.time()))
            now = time.time()
            for key, st in self.state.items():
                row = snapshot_row(nxt, st, now)
                st.reset_flow()
                if row is not None:
                    self.files[key].write(nxt, row)
                    self.n_rows += 1
            nxt += 1
            if nxt < now:                      # si el proceso se atrasó, no escribir segundos en ráfaga
                nxt = int(now) + 1
            if now - last_flush >= 10:
                for f in self.files.values():
                    f.flush()
                self.liq_file.flush()
                self.fund_file.flush()
                last_flush = now
            if now - last_hb >= HEARTBEAT_EVERY_S:
                stale_hb = [k for k, s in self.state.items() if now - s.book_ts > 5]
                try:
                    write_heartbeat(self.out, heartbeat_payload(now, self.n_rows, self.n_msgs, self.n_liq, self.n_fund, stale_hb))
                except Exception as e:
                    log(f"no se pudo escribir el heartbeat: {e}")
                last_hb = now
            if now - last_report >= 300:
                stale = [k for k, s in self.state.items() if now - s.book_ts > 5]
                log(f"{self.n_rows:,} filas · {self.n_msgs:,} mensajes · {self.n_liq:,} liquidaciones" + (f" · sin libro reciente: {stale}" if stale else ""))
                last_report = now

    async def run(self, seconds: float | None = None) -> None:
        tasks = [asyncio.create_task(self.spot_loop()), asyncio.create_task(self.sampler_loop())]
        if self.with_liquidations:
            tasks.append(asyncio.create_task(self.liquidation_loop()))
            tasks.append(asyncio.create_task(self.funding_loop()))
        try:
            if seconds:
                await asyncio.wait_for(self.stop.wait(), timeout=seconds)
            else:
                await self.stop.wait()
        except asyncio.TimeoutError:
            pass
        self.stop.set()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for f in self.files.values():
            f.close()
        self.liq_file.close()
        self.fund_file.close()
        log(f"detenido · {self.n_rows:,} filas · {self.n_msgs:,} mensajes · {self.n_liq:,} liquidaciones · datos en {self.out.resolve()}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Graba libro de órdenes, flujo y liquidaciones de Binance.")
    ap.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    ap.add_argument("--out", default="data/book")
    ap.add_argument("--seconds", type=float, default=None, help="detenerse solo después de N segundos (para pruebas)")
    ap.add_argument("--spot-host", action="append", help="host de websocket spot (se puede repetir); por defecto prueba los oficiales")
    ap.add_argument("--no-liquidations", action="store_true")
    a = ap.parse_args()

    async def _run() -> None:
        rec = Recorder(a.symbols, Path(a.out), a.spot_host or SPOT_HOSTS, with_liquidations=not a.no_liquidations)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, rec.stop.set)
            except NotImplementedError:      # Windows: Ctrl+C llega como KeyboardInterrupt
                pass
        await rec.run(a.seconds)

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        log("interrumpido por el usuario")


if __name__ == "__main__":
    main()

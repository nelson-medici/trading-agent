"""
E31 · Parte B · Escáner de eventos en sombra (preregistro engine/docs/prereg-e31-capturador-eventos-20261210.md).

Cada 5 min (+45 s) mantiene en disco (engine/data/event_scanner/, ignorado por git) series de 5m por símbolo
(OHLC, volumen comprador agresor, open interest, ratio de cuentas top traders) a partir de endpoints PÚBLICOS de
Binance futuros, detecta las familias F1–F7 del preregistro (más F8 liquidaciones y F9 desbalance de libro, que solo
existen en vivo y salen de los archivos del grabador) y registra cada evento en `event_shadow_signals` (migración 026).
Después resuelve a 1 h / 4 h / 24 h con la regla del preregistro. NO opera, no toca capital, ledger, portafolio ni
ningún archivo versionado: solo informa.

Convenciones (las del preregistro):
  - Vela `t` (apertura t, cierre t+5m) se asocia a la métrica con timestamp t+5m. Solo se evalúa una vela ya CERRADA.
  - z-scores con media y desvío de los 30 días PREVIOS (sin la vela actual); mínimo 3 días; se guarda la ventana usada.
  - Entrada a la APERTURA de la vela t+10m (una vela de demora adicional). Salida al cierre de la vela que completa H.
  - Se guarda el retorno LARGO crudo y el funding LARGO (positivo = el largo paga); el neto por lado sale de la vista
    v_event_shadow_stats: neto_largo = ret − 0,0014 − funding; neto_corto = −ret − 0,0014 + funding.
  - Enfriamiento de 4 h por familia y símbolo.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger()

ENGINE = Path(__file__).resolve().parents[2]
DATA_DIR = ENGINE / "data" / "event_scanner"
BOOK_DIR = ENGINE / "data" / "book"
TABLE = "event_shadow_signals"
STATS_VIEW = "v_event_shadow_stats"
CONFIG_KEY = "event_scanner"
BASE_URL = "https://fapi.binance.com"

UNIVERSE = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "LINK", "AVAX", "LTC", "DOT", "TRX", "ATOM", "NEAR",
            "FIL", "APT", "ARB", "OP", "INJ", "1000PEPE"]
DEFAULTS: dict = {"enabled": False, "symbols": None}

BAR_MS = 300_000
BARS_PER_DAY = 288
WIN_BARS = 30 * BARS_PER_DAY        # 30 días previos
MIN_BARS = 3 * BARS_PER_DAY         # mínimo 3 días de historia
HISTORY_DAYS = 30
LOOKBACK_BARS = 12                  # velas cerradas que se re-evalúan en cada corrida (idempotente por clave única)
COOLDOWN_MS = 4 * 3600_000
ENTRY_DELAY_MS = 2 * BAR_MS         # apertura de la vela t+10m
HORIZONS = {"1h": 60, "4h": 240, "24h": 1440}   # minutos
COST_RT = 0.0014                    # 0,07 % por lado, ida y vuelta

# familia -> lado "fade" (hipótesis principal). El lado "follow" es el opuesto.
FADE_SIDE = {"F1": "long", "F2": "short", "F3": "short", "F4": "long", "F5a": "short", "F5b": "long",
             "F6a": "short", "F6b": "long", "F7a": "short", "F7b": "long",
             "F8a": "long", "F8b": "short", "F9a": "short", "F9b": "long"}
Z_OI, Z_FLOW, Z_LS = 4.0, 4.0, 3.0
FUND_HI, FUND_LO = 0.0005, -0.0003  # F5a / F5b (tasa liquidada)
# F8: liquidaciones USD en 5 min, z >= 4 vs 7 días previos de sumas de 5 min. Piso de USD agregado (desviación,
# ver informe): con series casi todo ceros una liquidación mínima daría z enorme sin significado.
Z_LIQ, LIQ_WIN_BARS, LIQ_MIN_USD = 4.0, 7 * BARS_PER_DAY, 10_000.0
# F9: media 5m de imb10, |z| >= 3 vs 24 h previas de medias de 5 min (mínimo 12 h: no hay 3 días en una ventana de 24 h)
Z_BOOK, BOOK_WIN_BARS, BOOK_MIN_BARS = 3.0, BARS_PER_DAY, BARS_PER_DAY // 2

# límites de uso (públicos, sin credenciales)
MAX_REQ_PER_MIN = 150
MIN_INTERVAL_S = 60.0 / MAX_REQ_PER_MIN
MAX_REQ_PER_RUN = 120   # validador S1: con ~0,4-1 s por pedido queda lejos del timeout de 240 s del job
HTTP_TIMEOUT_S = 10
KLINE_LIMIT, METRIC_LIMIT = 1500, 500
FUNDING_REFRESH_MS = 30 * 60_000

COLS = ["open", "high", "low", "close", "vol", "tbuy", "oi", "ls"]


# ------------------------------------------------------------------ utilidades puras

def api_symbol(s: str) -> str:
    """'BTC' | 'BTC/USDT' | 'btcusdt' -> 'BTCUSDT'."""
    s = s.replace("/", "").upper()
    return s if s.endswith("USDT") else s + "USDT"


def db_symbol(s: str) -> str:
    return api_symbol(s)[:-4] + "/USDT"


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def ms_of(x) -> int:
    t = pd.Timestamp(x)
    return int((t if t.tzinfo else t.tz_localize("UTC")).timestamp() * 1000)


def last_closed_bar(now_ms: int) -> int:
    """Apertura (ms) de la última vela de 5m ya cerrada."""
    return (now_ms // BAR_MS) * BAR_MS - BAR_MS


def grid(df: pd.DataFrame) -> pd.DataFrame:
    """Reindexa a la grilla completa de 5m (los huecos quedan NaN) para que las ventanas sean por tiempo."""
    if df.empty:
        return df
    return df.reindex(np.arange(int(df.index.min()), int(df.index.max()) + 1, BAR_MS))


def rolling_z(x: pd.Series, win: int, min_n: int) -> tuple[pd.Series, pd.Series]:
    """z de x[i] contra las `win` observaciones PREVIAS (excluye i). Devuelve (z, n usadas).
    NaN si hay menos de min_n observaciones válidas o desvío 0. Solo mira hacia atrás."""
    r = x.shift(1).rolling(win, min_periods=min_n)
    mean, std, n = r.mean(), r.std(), r.count()
    z = (x - mean) / std.where(std > 0)
    return z, n


@dataclass
class Event:
    family: str
    bar_ts: int                     # apertura (ms) de la vela detectada
    metric: float
    z: float | None
    window_days: float | None
    meta: dict = field(default_factory=dict)

    @property
    def fade_side(self) -> str:
        return FADE_SIDE[self.family]


def _emit(out: list[Event], family: str, ts: int, metric, z, n, **meta) -> None:
    out.append(Event(family, int(ts), float(metric), None if z is None else float(z),
                     None if n is None else round(float(n) / BARS_PER_DAY, 3), meta))


# ------------------------------------------------------------------ detectores (puros)

def detect_market(df: pd.DataFrame, since_ts: int, upto_ts: int) -> list[Event]:
    """F1–F4, F6, F7 sobre velas con apertura en [since_ts, upto_ts]. df indexado por apertura (ms)."""
    out: list[Event] = []
    if df.empty:
        return out
    g = grid(df)
    c, oi = g["close"].astype(float), g["oi"].astype(float)
    buy = g["tbuy"].astype(float)
    sell = g["vol"].astype(float) - buy
    with np.errstate(all="ignore"):
        d15, d60 = np.log(oi / oi.shift(3)), np.log(oi / oi.shift(12))
        r15, r60 = np.log(c / c.shift(3)), np.log(c / c.shift(12))
        flow = np.log(buy.rolling(3).sum() / sell.rolling(3).sum())
    z15, n15 = rolling_z(d15.replace([np.inf, -np.inf], np.nan), WIN_BARS, MIN_BARS)
    z60, n60 = rolling_z(d60.replace([np.inf, -np.inf], np.nan), WIN_BARS, MIN_BARS)
    zf, nf = rolling_z(flow.replace([np.inf, -np.inf], np.nan), WIN_BARS, MIN_BARS)
    zl, nl = rolling_z(g["ls"].astype(float), WIN_BARS, MIN_BARS)
    for ts in g.index[(g.index >= since_ts) & (g.index <= upto_ts)]:
        a, b, f, lz = z15[ts], z60[ts], zf[ts], zl[ts]
        if a <= -Z_OI and r15[ts] < 0:
            _emit(out, "F1", ts, d15[ts], a, n15[ts], r15=float(r15[ts]))
        if a <= -Z_OI and r15[ts] > 0:
            _emit(out, "F2", ts, d15[ts], a, n15[ts], r15=float(r15[ts]))
        if b >= Z_OI and r60[ts] > 0:
            _emit(out, "F3", ts, d60[ts], b, n60[ts], r60=float(r60[ts]))
        if b >= Z_OI and r60[ts] < 0:
            _emit(out, "F4", ts, d60[ts], b, n60[ts], r60=float(r60[ts]))
        if f >= Z_FLOW:
            _emit(out, "F6a", ts, flow[ts], f, nf[ts])
        if f <= -Z_FLOW:
            _emit(out, "F6b", ts, flow[ts], f, nf[ts])
        if lz >= Z_LS:
            _emit(out, "F7a", ts, g["ls"][ts], lz, nl[ts])
        if lz <= -Z_LS:
            _emit(out, "F7b", ts, g["ls"][ts], lz, nl[ts])
    return out


def detect_funding(funding: list[tuple[int, float]], since_ts: int, upto_ts: int) -> list[Event]:
    """F5: tasa de funding YA liquidada en un corte. La vela detectada es la que cierra en el corte (apertura S−5m),
    así la entrada (apertura t+10m) cae en la primera vela posterior al corte. bar_ts en [since_ts, upto_ts]."""
    out: list[Event] = []
    for t, rate in funding:
        bar = (t // 60_000 * 60_000) // BAR_MS * BAR_MS - BAR_MS
        if not since_ts <= bar <= upto_ts:
            continue
        if rate >= FUND_HI:
            _emit(out, "F5a", bar, rate, None, None, settle_ms=t)
        elif rate <= FUND_LO:
            _emit(out, "F5b", bar, rate, None, None, settle_ms=t)
    return out


def detect_liquidations(liq: pd.DataFrame, since_ts: int, upto_ts: int) -> list[Event]:
    """F8a (largos liquidados = órdenes SELL) y F8b (cortos = BUY): USD sumados por vela de 5m, z >= 4 contra las
    sumas de 5m de los 7 días previos. liq: columnas ts_ms, side, usd."""
    out: list[Event] = []
    if liq is None or liq.empty:
        return out
    bars = (liq["ts_ms"].astype("int64") // BAR_MS) * BAR_MS
    lo = int(bars.min())
    idx = np.arange(lo, max(upto_ts, int(bars.max())) + 1, BAR_MS)
    for fam, side in (("F8a", "SELL"), ("F8b", "BUY")):
        m = liq["side"] == side
        s = liq.loc[m, "usd"].astype(float).groupby(bars[m]).sum().reindex(idx, fill_value=0.0)
        z, n = rolling_z(s, LIQ_WIN_BARS, MIN_BARS)
        for ts in s.index[(s.index >= since_ts) & (s.index <= upto_ts)]:
            if z[ts] >= Z_LIQ and s[ts] >= LIQ_MIN_USD:
                _emit(out, fam, ts, s[ts], z[ts], n[ts])
    return out


def detect_book(imb: pd.Series, since_ts: int, upto_ts: int) -> list[Event]:
    """F9a/F9b: media de 5 min de imb10 con z >= +3 / <= −3 contra 24 h previas de medias de 5 min."""
    out: list[Event] = []
    if imb is None or imb.empty:
        return out
    s = grid(imb.to_frame("v"))["v"]
    z, n = rolling_z(s, BOOK_WIN_BARS, BOOK_MIN_BARS)
    for ts in s.index[(s.index >= since_ts) & (s.index <= upto_ts)]:
        if z[ts] >= Z_BOOK:
            _emit(out, "F9a", ts, s[ts], z[ts], n[ts])
        elif z[ts] <= -Z_BOOK:
            _emit(out, "F9b", ts, s[ts], z[ts], n[ts])
    return out


def apply_cooldown(events: list[Event], prior: dict[str, list[int]]) -> list[Event]:
    """Una familia no vuelve a disparar en el símbolo por 4 h tras un evento (de la base `prior` o aceptado antes).
    Un evento cuya vela ya está en `prior` se deja pasar (el upsert lo ignora: idempotencia)."""
    kept: list[Event] = []
    seen: dict[str, list[int]] = {k: list(v) for k, v in prior.items()}
    for e in sorted(events, key=lambda e: (e.bar_ts, e.family)):
        before = seen.setdefault(e.family, [])
        if e.bar_ts in before:
            kept.append(e)
        elif not any(0 < e.bar_ts - t < COOLDOWN_MS for t in before):
            kept.append(e)
            before.append(e.bar_ts)
    return kept


# ------------------------------------------------------------------ retornos, funding y resolución (puros)

def funding_between(funding: list[tuple[int, float]], entry_ms: int, exit_ms: int) -> float:
    """Suma de las tasas liquidadas con corte estrictamente dentro de (entrada, salida]. Positivo = el largo paga.
    El corte se redondea al minuto (Binance lo publica con unos ms de atraso)."""
    return float(sum(r for t, r in funding if entry_ms < t // 60_000 * 60_000 <= exit_ms))


def net_returns(ret_long: float, funding_long: float) -> tuple[float, float]:
    """(neto_largo, neto_corto) con costo ida y vuelta 0,14 % y funding del largo."""
    return ret_long - COST_RT - funding_long, -ret_long - COST_RT + funding_long


def make_row(ev: Event, symbol: str) -> dict:
    return {"bar_ts": iso(ev.bar_ts), "symbol": db_symbol(symbol), "family": ev.family, "fade_side": ev.fade_side,
            "metric_value": ev.metric, "z": ev.z, "window_days": ev.window_days,
            "entry_ts": iso(ev.bar_ts + ENTRY_DELAY_MS), "meta": ev.meta, "pending": True}


def _has(df: pd.DataFrame, ts: int, col: str) -> bool:
    return ts in df.index and bool(pd.notna(df.at[ts, col]))


def resolve_row(row: dict, df: pd.DataFrame, funding: list[tuple[int, float]], funding_through: int) -> dict:
    """Campos nuevos de una fila pendiente. Entrada: apertura de la vela de entry_ts (si ya cerró). Horizonte H:
    cierre de la vela que completa H (apertura entry+H−5m), solo si existe y el funding está al día hasta la salida."""
    upd: dict = {}
    entry_ms = ms_of(row["entry_ts"])
    price = row.get("entry_price")
    if price is None and _has(df, entry_ms, "open"):
        price = float(df.at[entry_ms, "open"])
        upd["entry_price"] = price
    if price is None or not price > 0:
        return upd
    for name, minutes in HORIZONS.items():
        if row.get(f"ret_long_{name}") is not None:
            continue
        exit_ms = entry_ms + minutes * 60_000
        last_bar = exit_ms - BAR_MS
        if not _has(df, last_bar, "close") or funding_through < exit_ms + 60_000:   # validador S5: margen por publicación tardía del corte
            continue
        upd[f"ret_long_{name}"] = float(df.at[last_bar, "close"]) / price - 1
        upd[f"funding_long_{name}"] = funding_between(funding, entry_ms, exit_ms)
    done = all(row.get(f"ret_long_{n}") is not None or f"ret_long_{n}" in upd for n in HORIZONS)
    if done:
        upd["pending"] = False
    return upd


# ------------------------------------------------------------------ archivos del grabador (F8 / F9)

def _read_csv_any(path: Path, usecols: list[str]) -> pd.DataFrame | None:
    for p in (path, Path(str(path) + ".gz")):
        if p.exists():
            try:
                return pd.read_csv(p, usecols=lambda c: c in usecols)
            except Exception as e:  # archivo a medio escribir o corrupto: se ignora
                log.warning("event_scanner_book_file_unreadable", path=str(p), error=str(e))
    return None


def _days(now_ms: int, n: int) -> list[str]:
    d0 = datetime.fromtimestamp(now_ms / 1000, timezone.utc).date()
    return [(d0 - timedelta(days=i)).isoformat() for i in range(n, -1, -1)]


def read_all_liquidations(book_dir: Path, now_ms: int, days: int = 8) -> pd.DataFrame | None:
    """Liquidaciones de todos los símbolos (ts_ms, symbol, side, usd) de los últimos `days` días, o None sin archivos."""
    frames = []
    for d in _days(now_ms, days):
        f = _read_csv_any(book_dir / "_liquidations" / f"{d}.csv", ["ts_ms", "symbol", "side", "usd"])
        if f is not None and not f.empty:
            frames.append(f)
    return pd.concat(frames, ignore_index=True) if frames else None


def read_liquidations(book_dir: Path, symbol: str, now_ms: int, days: int = 8,
                      all_liq: pd.DataFrame | None = None) -> pd.DataFrame | None:
    """Liquidaciones del símbolo (ts_ms, side, usd), o None si no hay archivos. `all_liq` evita releer los archivos."""
    if all_liq is None:
        all_liq = read_all_liquidations(book_dir, now_ms, days)
    if all_liq is None:
        return None
    out = all_liq[all_liq["symbol"].astype(str).str.upper() == api_symbol(symbol)]
    return out[["ts_ms", "side", "usd"]] if not out.empty else None


def read_local(book_dir: Path, symbols: list[str], now_ms: int) -> dict:
    """Todo lo que viene del grabador (liquidaciones y libro) en una pasada; se llama con asyncio.to_thread."""
    all_liq = read_all_liquidations(book_dir, now_ms)
    return {s: (read_liquidations(book_dir, s, now_ms, all_liq=all_liq) if all_liq is not None else None,
                read_book_imb(book_dir, s, now_ms)) for s in symbols}


def read_book_imb(book_dir: Path, symbol: str, now_ms: int, days: int = 2) -> pd.Series | None:
    """Media de 5 min de imb10 (índice = apertura de la vela en ms) de los últimos `days` días, o None sin archivos."""
    frames = []
    for d in _days(now_ms, days):
        f = _read_csv_any(book_dir / api_symbol(symbol) / f"{d}.csv", ["ts", "imb10"])
        if f is not None and not f.empty:
            frames.append(f)
    if not frames:
        return None
    f = pd.concat(frames, ignore_index=True).dropna(subset=["ts", "imb10"])
    if f.empty:
        return None
    bar = (f["ts"].astype("int64") * 1000 // BAR_MS) * BAR_MS
    return f["imb10"].astype(float).groupby(bar).mean()


# ------------------------------------------------------------------ HTTP con límite de tasa y retroceso

class Backoff(Exception):
    pass


class Http:
    """GET público a fapi con ≤ 150 req/min. 429/418: guarda un retroceso (Retry-After o exponencial) y corta la corrida."""
    banned_until = 0.0
    strikes = 0

    def __init__(self):
        self._last = 0.0
        self.calls = 0

    async def __call__(self, path: str, params: dict):
        import aiohttp
        if time.time() < Http.banned_until:
            raise Backoff(f"retroceso activo {int(Http.banned_until - time.time())} s")
        wait = self._last + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last = time.monotonic()
        self.calls += 1
        try:
            async with aiohttp.ClientSession(trust_env=True) as s:
                async with s.get(BASE_URL + path, params=params,
                                 timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S)) as r:
                    if r.status in (429, 418):
                        Http.strikes += 1
                        delay = float(r.headers.get("Retry-After") or min(900, 30 * 2 ** Http.strikes))
                        Http.banned_until = time.time() + delay
                        raise Backoff(f"HTTP {r.status}: retroceso {int(delay)} s")
                    if r.status != 200:
                        log.warning("event_scanner_http_error", path=path, status=r.status, body=(await r.text())[:150])
                        return None
                    Http.strikes = 0
                    return await r.json()
        except Backoff:
            raise
        except Exception as e:   # red caída / timeout: la corrida sigue con lo que hay en disco
            log.warning("event_scanner_http_failed", path=path, error=str(e))
            return None


# ------------------------------------------------------------------ caché en disco (series de 5m y funding)

def load_cache(data_dir: Path, symbol: str) -> pd.DataFrame:
    p = data_dir / f"{api_symbol(symbol)}.csv"
    if p.exists():
        try:
            return pd.read_csv(p, index_col="ts").reindex(columns=COLS)
        except Exception as e:
            log.warning("event_scanner_cache_unreadable", path=str(p), error=str(e))
    return pd.DataFrame(columns=COLS, index=pd.Index([], name="ts", dtype="int64"), dtype=float)


def save_cache(data_dir: Path, symbol: str, df: pd.DataFrame, now_ms: int) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    df = df[df.index >= now_ms - (HISTORY_DAYS + 1) * 86_400_000]
    p = data_dir / f"{api_symbol(symbol)}.csv"
    tmp = p.with_suffix(".tmp")
    df.rename_axis("ts").to_csv(tmp)
    tmp.replace(p)


def load_state(data_dir: Path) -> dict:
    try:
        st = json.loads((data_dir / "_state.json").read_text(encoding="utf-8"))
        return {"funding": {}, "funding_through": {}, "next_funding": {}, **st}
    except Exception:
        return {"funding": {}, "funding_through": {}, "next_funding": {}}


def save_state(data_dir: Path, st: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = data_dir / "_state.json.tmp"
    tmp.write_text(json.dumps(st), encoding="utf-8")
    tmp.replace(data_dir / "_state.json")


def merge(df: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Une filas nuevas (las nuevas pisan los valores no nulos) y ordena por tiempo."""
    if new.empty:
        return df
    new = new[~new.index.duplicated(keep="last")]
    return new.combine_first(df).sort_index()[COLS] if not df.empty else new.sort_index().reindex(columns=COLS)


def parse_klines(rows: list, now_ms: int) -> pd.DataFrame:
    """Klines de fapi -> filas por apertura; descarta la vela en curso."""
    recs = {int(k[0]): {"open": float(k[1]), "high": float(k[2]), "low": float(k[3]), "close": float(k[4]),
                        "vol": float(k[5]), "tbuy": float(k[9])}
            for k in rows if int(k[0]) <= last_closed_bar(now_ms)}
    return pd.DataFrame.from_dict(recs, orient="index", columns=COLS) if recs else pd.DataFrame(columns=COLS)


def parse_metric(rows: list, field_name: str, col: str, now_ms: int) -> pd.DataFrame:
    """openInterestHist / topLongShortAccountRatio: timestamp = fin del periodo -> vela con apertura timestamp−5m."""
    recs = {int(r["timestamp"]) - BAR_MS: {col: float(r[field_name])} for r in rows
            if int(r["timestamp"]) - BAR_MS <= last_closed_bar(now_ms)}
    return pd.DataFrame.from_dict(recs, orient="index", columns=[col]).reindex(columns=COLS) if recs \
        else pd.DataFrame(columns=COLS)


ENDPOINTS = {  # nombre: (ruta, columna de avance, tamaño de página)
    "klines": ("/fapi/v1/klines", "close", KLINE_LIMIT),
    "oi": ("/futures/data/openInterestHist", "oi", METRIC_LIMIT),
    "ls": ("/futures/data/topLongShortAccountRatio", "ls", METRIC_LIMIT),
}


def _params(ep: str, sym: str, start_ms: int) -> dict:
    p = {"symbol": api_symbol(sym), "startTime": start_ms, "limit": ENDPOINTS[ep][2]}
    return {**p, "interval": "5m"} if ep == "klines" else {**p, "period": "5m"}


def _parse(ep: str, rows: list, now_ms: int) -> pd.DataFrame:
    if ep == "klines":
        return parse_klines(rows, now_ms)
    return parse_metric(rows, "sumOpenInterest" if ep == "oi" else "longShortRatio", ep, now_ms)


def _next_start(df: pd.DataFrame, col: str, now_ms: int) -> int:
    """Primer instante a pedir: tras la última vela con dato; sin datos, el inicio del backfill (30 días; los
    endpoints de /futures/data solo guardan 30 días, por eso se deja 1 h de margen)."""
    floor = now_ms - HISTORY_DAYS * 86_400_000 + 3_600_000
    s = df[col].dropna() if col in df else pd.Series(dtype=float)
    return max(int(s.index.max()) + BAR_MS, floor) if len(s) else floor


async def sync_series(get, data: dict[str, pd.DataFrame], symbols: list[str], now_ms: int,
                      budget: int = MAX_REQ_PER_RUN) -> dict:
    """Actualiza incrementalmente las series de todos los símbolos, una página por símbolo/endpoint en rondas, hasta
    agotar el presupuesto de pedidos de la corrida (el backfill de 30 días se reparte en varias corridas)."""
    done: set[tuple[str, str]] = set()
    used = 0
    changed: set[str] = set()
    while used < budget:
        progressed = False
        for sym in symbols:
            for ep, (path, col, limit) in ENDPOINTS.items():
                if used >= budget:
                    break
                if (sym, ep) in done:
                    continue
                start = _next_start(data[sym], col, now_ms)
                if start > last_closed_bar(now_ms):
                    done.add((sym, ep))
                    continue
                rows = await get(path, _params(ep, sym, start))
                used += 1
                progressed = True
                if not isinstance(rows, list) or not rows:
                    done.add((sym, ep))
                    continue
                new = _parse(ep, rows, now_ms)
                if not new.empty:
                    data[sym] = merge(data[sym], new)
                    changed.add(sym)
                if len(rows) < limit or new.empty:
                    done.add((sym, ep))
        if not progressed:
            break
    return {"requests": used, "changed": sorted(changed)}


def note_premium(state: dict, premium) -> None:
    """De /fapi/v1/premiumIndex (una llamada para todos) guarda el próximo corte de funding de cada símbolo."""
    nxt = state.setdefault("next_funding", {})
    for it in premium if isinstance(premium, list) else []:
        if isinstance(it, dict) and it.get("nextFundingTime"):
            nxt[str(it.get("symbol", "")).upper()] = int(it["nextFundingTime"])


async def sync_funding(get, state: dict, symbols: list[str], pending_exits: dict[str, int], now_ms: int,
                       cuts: dict | None = None) -> int:
    """Historial de funding liquidado (/fapi/v1/fundingRate), incremental. Se pide si pasaron 30 min desde la última
    consulta, si acaba de pasar el corte anunciado por premiumIndex, o si una fila pendiente necesita funding hasta
    una salida posterior a la última consulta."""
    n = 0
    for sym in symbols:
        k = api_symbol(sym)
        through = int(state["funding_through"].get(k, 0))
        # validador S2: el corte a comparar es el anunciado ANTES de refrescar premiumIndex en esta corrida
        cut = int((cuts if cuts is not None else state.get("next_funding", {})).get(k, 0)) + 5_000
        need = (now_ms - through >= FUNDING_REFRESH_MS or pending_exits.get(k, 0) > through
                or (cut <= now_ms and through < cut))
        if not need:
            continue
        hist = state["funding"].setdefault(k, [])
        start = (hist[-1][0] + 1) if hist else now_ms - (HISTORY_DAYS + 1) * 86_400_000
        rows = await get("/fapi/v1/fundingRate", {"symbol": k, "startTime": start, "limit": 1000})
        n += 1
        if not isinstance(rows, list):
            continue
        for r in rows:
            hist.append([int(r["fundingTime"]), float(r["fundingRate"])])
        state["funding"][k] = hist[-(HISTORY_DAYS + 2) * 3:]
        state["funding_through"][k] = now_ms
    return n


# ------------------------------------------------------------------ ciclo

def normalize_symbols(cfg: dict) -> list[str]:
    syms = cfg.get("symbols") or UNIVERSE
    return [api_symbol(s)[:-4] for s in syms]


async def run(db, get, raw_cfg: dict | None, now: datetime | None = None, data_dir: Path | None = None,
              book_dir: Path | None = None) -> dict:
    """Un ciclo: actualiza series, detecta eventos de velas recién cerradas, los registra y resuelve los pendientes."""
    cfg = {**DEFAULTS, **(raw_cfg or {})}
    if not cfg.get("enabled"):
        return {"skipped": "disabled"}
    data_dir, book_dir = data_dir or DATA_DIR, book_dir or BOOK_DIR
    now = now or datetime.now(timezone.utc)
    now_ms = int(now.timestamp() * 1000)
    symbols = normalize_symbols(cfg)
    summary: dict = {"symbols": len(symbols), "events": 0, "resolved": 0, "requests": 0}

    data = {s: load_cache(data_dir, s) for s in symbols}
    state = load_state(data_dir)
    pending = await db.select(TABLE, filters={"pending": True})
    exits: dict[str, int] = {}      # salida más lejana ya vencida y aún sin resolver, por símbolo
    for r in pending:
        k = api_symbol(r["symbol"])
        for name, minutes in HORIZONS.items():
            ex = ms_of(r["entry_ts"]) + minutes * 60_000
            if r.get(f"ret_long_{name}") is None and ex <= now_ms:
                exits[k] = max(exits.get(k, 0), ex)

    before = {s: data[s] for s in symbols}   # merge devuelve un objeto nuevo cuando cambia algo
    try:
        cuts = dict(state.get("next_funding", {}))
        note_premium(state, await get("/fapi/v1/premiumIndex", {}))
        s = await sync_series(get, data, symbols, now_ms)
        summary["requests"] = s["requests"] + 1 + await sync_funding(get, state, symbols, exits, now_ms, cuts)
    except Backoff as e:
        summary["backoff"] = str(e)
        log.warning("event_scanner_backoff", detail=str(e))
    finally:
        # validador S1: se guarda lo bajado aunque la corrida se corte (retroceso o timeout del job)
        for sym in symbols:
            if data[sym] is not before[sym]:
                save_cache(data_dir, sym, data[sym], now_ms)
        save_state(data_dir, state)

    upto = last_closed_bar(now_ms)
    since = upto - (LOOKBACK_BARS - 1) * BAR_MS
    recent = await db.select(TABLE, columns=["symbol", "family", "bar_ts"], order_by="-bar_ts", limit=3000)
    prior_by: dict[str, dict[str, list[int]]] = {}
    for r in recent:
        prior_by.setdefault(api_symbol(r["symbol"]), {}).setdefault(r["family"], []).append(ms_of(r["bar_ts"]))

    local = await asyncio.to_thread(read_local, book_dir, symbols, now_ms)   # validador S3: fuera del loop de eventos
    rows: list[dict] = []
    for sym in symbols:
        k = api_symbol(sym)
        events = detect_market(data[sym], since, upto)
        events += detect_funding([(t, r) for t, r in state["funding"].get(k, [])], since, upto)
        liq, imb = local[sym]
        if liq is not None:
            events += detect_liquidations(liq, since, upto)
        if imb is not None:
            events += detect_book(imb, since, upto)
        for ev in apply_cooldown(events, prior_by.get(k, {})):
            rows.append(make_row(ev, sym))
    if rows:
        ins = await db.upsert(TABLE, rows, on_conflict="symbol,family,bar_ts", ignore_duplicates=True)
        summary["events"] = len(ins)

    for r in pending:
        k = api_symbol(r["symbol"])
        if k[:-4] not in data:
            continue
        funding = [(int(t), float(x)) for t, x in state["funding"].get(k, [])]
        upd = resolve_row(r, data[k[:-4]], funding, int(state["funding_through"].get(k, 0)))
        if upd:
            await db.update(TABLE, upd, {"id": r["id"]})
            summary["resolved"] += sum(1 for x in upd if x.startswith("ret_long_"))
    return summary


# ------------------------------------------------------------------ resumen diario

def format_report(stats: list[dict]) -> str:
    lines = []
    for r in sorted(stats, key=lambda r: (r["family"], r["variant"], int(str(r["horizon"]).rstrip("h")))):
        pf = "-" if r.get("pf") is None else f"{float(r['pf']):.2f}"
        lines.append(f"{r['family']} {r['variant']} {r['horizon']}: n {r['n']}, acierto {float(r['win_rate']):.0%}, "
                     f"EV neto {float(r['ev_net']) * 100:+.2f} %, PF {pf}")
    return "; ".join(lines) if lines else "Sin eventos resueltos todavía."


async def daily_report(db, raw_cfg: dict | None) -> dict:
    """Publica en alerts (category research) el resumen por familia × variante × horizonte (solo filas resueltas)."""
    if not {**DEFAULTS, **(raw_cfg or {})}.get("enabled"):
        return {"skipped": "disabled"}
    stats = await db.select(STATS_VIEW)
    await db.insert("alerts", {
        "level": "info", "category": "research", "title": "[E31] eventos en sombra",
        "message": format_report(stats), "metadata": {"stats": stats},
    })
    return {"rows": len(stats)}

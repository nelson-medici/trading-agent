"""Laboratorio 1m en sombra del scalper (SOLO registra y resuelve señales).

Objetivo: que el scalper aprenda a cadencia de 1 minuto sin gastar el pool operativo en comisiones.
Modelado sobre el registrador E12 (research/candle_shadow.py): funciones puras + I/O delgado, upsert que
ignora duplicados, tabla propia `scalper_lab_signals` (migración 021).

Qué hace
  - record:  por símbolo de la watchlist baja velas 1m, se queda con las CERRADAS y evalúa CADA sub-señal del
             scalper por separado y en ambas direcciones (orb, vwap, pullback, bollinger, rsi, momentum),
             SIN `disabled_strategies`, SIN filtros de sesión (cooldowns, ventana horaria, régimen, sesgo, modo)
             y SIN `min_confirmations`: el laboratorio mide toda señal cruda. Los parámetros son los de
             producción (`merged_params` de `scalper.config`), salvo `allow_short=True` forzado (se miden ambas
             direcciones aunque producción tenga shorts apagados).
  - resolve: pasados 65 min, baja las velas t+1.. y calcula el resultado: retornos a 5/15/30/60 min, MFE/MAE y la
             simulación de las reglas de salida de producción (stop, target, time stop, breakeven, trailing).

Qué NO hace: no abre sesiones, no opera, no toca capital/ledger/ahorros; solo escribe en `scalper_lab_signals`.

Convenciones y límites documentados
  - bid/ask: se usa el ÚLTIMO CIERRE para ambos (spread 0). No hay libro en velas históricas; la señal de producción
    verá un spread real. Ninguna de las sub-señales usa profundidad de libro, solo `bid/ask` para spread/entrada.
  - La entrada simulada es la APERTURA de t+1; stop/target se re-anclan a esa entrada conservando las distancias
    que propuso la señal (distancia = |entrada_señal - nivel|).
  - La simulación de salida es a nivel vela (OHLC): dentro de una vela no se sabe el orden de los ticks, así que
    stop gana si stop y target caen en la misma vela, y breakeven/trailing se actualizan al cierre de la vela
    (valen desde la vela siguiente). Un gap que abre más allá del stop se llena a la apertura.
  - El corte `horizon` (60 min) no existe en producción: es el tope del laboratorio.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import structlog

from src.execution import perp_sim
from src.scalper import indicators as ind

log = structlog.get_logger()

TABLE = "scalper_lab_signals"
ON_CONFLICT = "symbol,signal,direction,bar_open_time"

FETCH_LIMIT = 400              # velas 1m por símbolo (VWAP 120; tendencia 15m necesita 22 velas de 15m)
CATCH_UP = 3                   # últimas N velas cerradas que se reevalúan de forma causal
MIN_CLOSED = 61                # mínimo de velas cerradas para evaluar (las señales piden 35-120 según el caso)
RESOLVE_AFTER_MIN = 65         # t+60 cierra en t+61; 65 da margen al exchange
NO_DATA_AFTER_H = 24
HORIZON_MIN = 60
FWD_MINUTES = (5, 15, 30, 60)
COST_TAKER = 0.0020            # ida y vuelta, taker
COST_MAKER = 0.0004            # ida y vuelta, maker
MAX_RESOLVE_ROWS = 100        # tope por corrida: el cliente de DB es síncrono y bloquea el loop
MAX_FETCH_PER_SYMBOL = 5
RESOLVE_FETCH_LIMIT = 1000     # tope de velas por llamada de Binance

# nombre de señal, dirección, función (df, bid, ask, params) -> EntrySignal
SIGNAL_SPECS: tuple[tuple[str, int, object], ...] = (
    ("orb_breakout", 1, lambda d, b, a, p: ind.orb_entry_signal(d, b, a, p, direction="long")),
    ("orb_breakout", -1, lambda d, b, a, p: ind.orb_entry_signal(d, b, a, p, direction="short")),
    ("vwap_bounce", 1, lambda d, b, a, p: ind.vwap_bounce_signal(d, b, a, p, direction="long")),
    ("vwap_bounce", -1, lambda d, b, a, p: ind.vwap_bounce_signal(d, b, a, p, direction="short")),
    ("trend_pullback", 1, lambda d, b, a, p: ind.trend_pullback_signal(d, b, a, p, direction="long")),
    ("trend_pullback", -1, lambda d, b, a, p: ind.trend_pullback_signal(d, b, a, p, direction="short")),
    ("bollinger_bounce", 1, lambda d, b, a, p: ind.bollinger_scalp_signal(d, b, a, p, direction="long")),
    ("bollinger_bounce", -1, lambda d, b, a, p: ind.bollinger_scalp_signal(d, b, a, p, direction="short")),
    ("rsi_cross", 1, lambda d, b, a, p: ind.rsi_entry_signal(d, b, a, p)),
    ("rsi_cross", -1, lambda d, b, a, p: ind.short_rsi_signal(d, b, a, p)),
    ("momentum", 1, lambda d, b, a, p: ind.entry_signal(d, b, a, p)),
    ("momentum", -1, lambda d, b, a, p: ind.short_breakdown_signal(d, b, a, p)),
)
SIGNAL_NAMES = tuple(dict.fromkeys(s[0] for s in SIGNAL_SPECS))


# ---------------------------------------------------------------- funciones puras

def lab_params(cfg: dict | None) -> dict:
    """Parámetros de producción (merged_params) con `allow_short` forzado: el laboratorio mide ambas direcciones.
    Sin `disabled_strategies` (no se consulta) ni claves privadas de alta confianza (`_vwap_*`, `_bb_*`)."""
    p = ind.merged_params({k: v for k, v in (cfg or {}).items() if k != "lab"})
    p["allow_short"] = True
    return p


_PERP_KEYS = ("venue", "leverage", "perp_slippage_per_side")


def params_version(p: dict) -> str:
    """Huella corta de los parámetros usados (solo claves escalares; ordenada, determinista)."""
    scal = {k: v for k, v in sorted(p.items()) if isinstance(v, (int, float, str, bool)) or v is None}
    if scal.get("venue", "spot") == "spot":
        # Claves del modo perp: en spot no cambian nada, así que no deben cambiar la huella (serie continua).
        for k in _PERP_KEYS:
            scal.pop(k, None)
    return "lab1-" + hashlib.sha1(json.dumps(scal, sort_keys=True, default=str).encode()).hexdigest()[:10]


def rows_to_df(rows: list[dict]) -> pd.DataFrame:
    """Filas de CryptoMarketData.fetch_ohlcv -> DataFrame ts/open/high/low/close/volume (ts UTC, orden ascendente)."""
    cols = ["ts", "open", "high", "low", "close", "volume"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)[cols]
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for c in cols[1:]:
        df[c] = pd.to_numeric(df[c])
    return df.drop_duplicates("ts", keep="last").sort_values("ts").reset_index(drop=True)


def closed_only(df: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """Solo velas 1m cerradas: descarta SIEMPRE la última fila (vela en curso que devuelve Binance) y exige
    apertura + 1 min <= now. No depende de que el reloj local coincida con el del exchange."""
    if df.empty:
        return df
    df = df.iloc[:-1]
    if df.empty:
        return df
    return df[df["ts"] + pd.Timedelta(minutes=1) <= pd.Timestamp(now)].reset_index(drop=True)


def _with_forming(closed: pd.DataFrame) -> pd.DataFrame:
    """Las sub-señales de producción descartan la última fila (vela en formación). Se le agrega una vela ficticia
    construida SOLO con el cierre de t (volumen 0), que la señal descarta: no entra información futura."""
    last = closed.iloc[-1]
    row = {"ts": last["ts"] + pd.Timedelta(minutes=1), "open": last["close"], "high": last["close"],
           "low": last["close"], "close": last["close"], "volume": 0.0}
    return pd.concat([closed, pd.DataFrame([row])], ignore_index=True)


def _trend_sign(closed: pd.DataFrame, minutes: int) -> int:
    """Signo (EMA9 - EMA21) sobre velas de `minutes` min COMPLETAS al cierre de t (0 si faltan datos)."""
    end = closed["ts"].iloc[-1] + pd.Timedelta(minutes=1)          # instante en que cierra t
    g = closed.set_index("ts").resample(f"{minutes}min", origin="epoch")
    b = pd.DataFrame({"close": g["close"].last(), "n": g["close"].count()}).dropna()
    b = b[(b.index + pd.Timedelta(minutes=minutes) <= end) & (b["n"] >= minutes)]
    if len(b) < 22:
        return 0
    diff = float(ind.ema(b["close"], 9).iloc[-1] - ind.ema(b["close"], 21).iloc[-1])
    return int(np.sign(diff))


def _num(x):
    """Valor JSON seguro: NaN/inf -> None; numpy -> Python."""
    if isinstance(x, (np.floating, float)):
        x = float(x)
        return x if math.isfinite(x) else None
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    return x


def _clean_detail(d: dict) -> dict:
    return {k: _num(v) for k, v in d.items() if isinstance(_num(v), (int, float, str, bool, type(None)))}


def common_features(closed: pd.DataFrame, p: dict) -> dict:
    """Contexto de t, causal: ATR, RSI, volumen vs media de 20 velas previas, distancia al VWAP 2h, tendencia 5m/15m."""
    d = closed
    close = d["close"]
    last = float(close.iloc[-1])
    a = float(ind.atr(d).iloc[-1])
    rsi = float(ind._rsi(close, int(p["rsi_period"])).iloc[-1])
    avg_vol = float(d["volume"].iloc[-21:-1].mean()) if len(d) > 21 else 0.0
    vol_ratio = float(d["volume"].iloc[-1]) / avg_vol if avg_vol > 0 else None
    w = d.iloc[-120:]
    tp = (w["high"] + w["low"] + w["close"]) / 3
    vsum = float(w["volume"].sum())
    vwap = float((tp * w["volume"]).sum() / vsum) if vsum > 0 else None
    return {
        "atr": _num(a), "atr_pct": _num(a / last) if last > 0 else None, "rsi": _num(rsi),
        "vol_ratio": _num(vol_ratio),
        "dist_vwap": _num((last - vwap) / vwap) if vwap else None,
        "trend_5m": _trend_sign(d, 5), "trend_15m": _trend_sign(d, 15),
        "hour_utc": int(d["ts"].iloc[-1].hour),
    }


def evaluate_signals(closed: pd.DataFrame, params: dict | None = None, errors: list | None = None) -> list[dict]:
    """Evalúa TODAS las sub-señales (ambas direcciones) en la ÚLTIMA vela de `closed` (solo velas cerradas).
    Pura y causal: nada posterior a t. Devuelve [{signal, direction, bar_open_time, entry, stop, target, features}].
    Una sub-señal que lanza excepción se omite y se anota en `errors` (no corta a las demás)."""
    if len(closed) < MIN_CLOSED:
        return []
    p = params if params is not None else lab_params(None)
    last = float(closed["close"].iloc[-1])
    if not (math.isfinite(last) and last > 0):
        return []
    df = _with_forming(closed)
    out: list[dict] = []
    feats: dict | None = None
    for name, direction, fn in SIGNAL_SPECS:
        try:
            sig = fn(df, last, last, p)       # bid = ask = último cierre
        except Exception as e:                # noqa: BLE001 - el laboratorio nunca debe romperse por una señal
            if errors is not None:
                errors.append((name, direction, f"{type(e).__name__}: {e}"))
            continue
        if not sig.ok:
            continue
        if feats is None:
            feats = common_features(closed, p)
        det = _clean_detail(sig.detail or {})
        out.append({
            "signal": name, "direction": direction, "bar_open_time": closed["ts"].iloc[-1],
            "entry": float(sig.entry), "stop": float(sig.stop), "target": float(sig.target),
            "features": {**feats, "reason": sig.reason, "risk_pct": _num(sig.risk_pct), "detail": det},
        })
    return out


def _stop_kind(stop: float, init_stop: float, entry: float, d: int, comm: float) -> str:
    if abs(stop - init_stop) < 1e-12:
        return "stop"
    be = entry * (1 + d * 2 * comm)
    return "trailing_stop" if d * (stop - be) > 1e-12 else "breakeven_stop"


def simulate_exit(d: int, entry: float, stop_dist: float, target_dist: float, after: pd.DataFrame,
                  p: dict, max_min: int = HORIZON_MIN) -> dict:
    """Simula las reglas de salida de producción (_manage_trade) sobre velas 1m t+1..t+max_min.
    La vela k (1-based) abre a k-1 min de la entrada. Orden por vela: stop (gana si coincide con target),
    target; luego se actualizan mejor precio, breakeven y trailing (valen desde la vela siguiente); luego time stop
    por cierre (held = k min >= time_stop_min y cierre < entry + time_stop_min_r*R, en el sentido de la dirección).
    Si nada dispara, sale 'horizon' al cierre de la vela max_min. Devuelve {exit_reason, exit_minutes, exit_price, gross_ret}."""
    comm = float(p["commission_per_side_pct"])
    r = stop_dist
    init_stop = entry - d * stop_dist
    stop = init_stop
    target = entry + d * target_dist
    be_moved = False
    best = entry
    hi = after["high"].to_numpy(float)
    lo = after["low"].to_numpy(float)
    op = after["open"].to_numpy(float)
    cl = after["close"].to_numpy(float)
    n = min(max_min, len(cl))
    reason, price, k_exit = "horizon", cl[n - 1], n
    for i in range(n):
        k = i + 1
        adverse, fav = (lo[i], hi[i]) if d > 0 else (hi[i], lo[i])
        if d * (adverse - stop) <= 0:                                  # stop (primero)
            reason = _stop_kind(stop, init_stop, entry, d, comm)
            price = op[i] if d * (op[i] - stop) <= 0 else stop         # gap más allá del stop: llena a la apertura
            k_exit = k
            break
        if d * (fav - target) >= 0:
            reason, price, k_exit = "target", target, k
            break
        best = max(best, fav) if d > 0 else min(best, fav)
        if not be_moved and d * (best - entry) >= p["breakeven_at_r"] * r:
            be = entry * (1 + d * 2 * comm)
            stop = max(stop, be) if d > 0 else min(stop, be)
            be_moved = True
        if d * (best - entry) >= p["trail_at_r"] * r:
            tr = best - d * r
            stop = max(stop, tr) if d > 0 else min(stop, tr)
        if k >= p["time_stop_min"] and d * (cl[i] - entry) < p["time_stop_min_r"] * r:
            reason, price, k_exit = "time_stop", cl[i], k
            break
    return {"exit_reason": reason, "exit_minutes": k_exit, "exit_price": float(price),
            "gross_ret": float(d * (price - entry) / entry)}


def compute_outcome(direction: int, sig_entry: float, sig_stop: float, sig_target: float,
                    bar_open: pd.Timestamp, after: pd.DataFrame, p: dict) -> dict | None:
    """Resultado de una señal. `after` = velas 1m cerradas desde t+1 (la primera abre en bar_open + 1 min).
    Devuelve None si faltan datos (no hay 60 velas consecutivas desde t+1): se reintenta más tarde.
    Retornos con signo de dirección (ganancia > 0); MFE/MAE como fracción de la entrada (ambos >= 0)."""
    if len(after) < HORIZON_MIN:
        return None
    w = after.iloc[:HORIZON_MIN]
    ts = pd.DatetimeIndex(w["ts"])
    expected = pd.date_range(pd.Timestamp(bar_open) + pd.Timedelta(minutes=1), periods=HORIZON_MIN, freq="min")
    if not ts.equals(expected):
        return None
    d = 1 if direction > 0 else -1
    # costo taker ida y vuelta = 2 × comisión por lado de la config (hoy 0,1 % → 0,20 %)
    cost_taker = 2 * float(p.get("commission_per_side_pct", COST_TAKER / 2))
    entry = float(w["open"].iloc[0])
    if not (math.isfinite(entry) and entry > 0):
        return None
    stop_dist, target_dist = abs(sig_entry - sig_stop), abs(sig_target - sig_entry)
    cl = w["close"].to_numpy(float)
    hi = w["high"].to_numpy(float)
    lo = w["low"].to_numpy(float)
    out: dict = {"status": "ok", "entry_price": entry}
    for m in FWD_MINUTES:
        out[f"fwd_{m}"] = float(d * (cl[m - 1] - entry) / entry)
    fav = (hi - entry) if d > 0 else (entry - lo)
    adv = (entry - lo) if d > 0 else (hi - entry)
    out["mfe_60"] = float(max(0.0, fav.max()) / entry)
    out["mae_60"] = float(max(0.0, adv.max()) / entry)
    if stop_dist > 0 and target_dist > 0:
        sim = simulate_exit(d, entry, stop_dist, target_dist, w, p)
        out.update(sim)
        out["net_taker"] = sim["gross_ret"] - cost_taker
        out["net_maker"] = sim["gross_ret"] - COST_MAKER
        # Perp simulado (USDⓈ-M VIP0 + slippage). Sin funding: con horizonte <= 60 min ~1 de cada 8 señales cruza 00/08/16 UTC; el funding medio
        # (~0,01 %/8 h) es despreciable frente al costo de ida y vuelta. El recorrido usa el breakeven spot (aprox.).
        out["net_perp_taker"] = sim["gross_ret"] - perp_sim.ROUND_TRIP_TAKER_PERP
        out["net_perp_maker"] = sim["gross_ret"] - perp_sim.ROUND_TRIP_MAKER_PERP
    else:
        out["exit_reason"] = "bad_levels"
    out["cost_taker"], out["cost_maker"] = cost_taker, COST_MAKER
    return out


# ---------------------------------------------------------------- registrador (I/O)

def _iso(ts: pd.Timestamp) -> str:
    return ts.to_pydatetime().isoformat()


async def _lab_config(db) -> tuple[dict, bool, list[str]]:
    cfg = await db.get_config_value("scalper.config") or {}
    lab = cfg.get("lab") or {}
    enabled = bool(lab.get("enabled", True))
    wl = cfg.get("watchlist")
    if not wl:
        from src.research.candle_shadow import SYMBOLS
        wl = list(SYMBOLS)
    return cfg, enabled, list(wl)


async def record_signals(now: datetime | None = None, *, market=None, db=None) -> int:
    """Registra señales nuevas del laboratorio. `market`/`db` solo para pruebas.
    Devuelve el nº de filas realmente insertadas (los duplicados los ignora la DB)."""
    now = now or datetime.now(timezone.utc)
    if db is None:
        from src.core.db import get_db
        db = get_db()
    cfg, enabled, watchlist = await _lab_config(db)
    if not enabled:
        return 0
    p = lab_params(cfg)
    pv = params_version(p)
    own_market = market is None
    created = 0
    try:
        if own_market:
            from src.data.market_crypto import CryptoMarketData
            market = CryptoMarketData()
        for sym in watchlist:
            try:
                created += await _record_symbol(sym, now, p, pv, market, db)
            except Exception as e:  # un símbolo que falla no corta a los demás
                log.warning("scalper_lab_symbol_failed", symbol=sym, error=str(e))
    finally:
        if own_market and market is not None:
            try:
                await market.close()
            except Exception as e:
                log.warning("scalper_lab_close_failed", error=str(e))
    return created


async def _record_symbol(sym: str, now: datetime, p: dict, pv: str, market, db) -> int:
    rows = await market.fetch_ohlcv(sym, "1m", FETCH_LIMIT)
    closed = closed_only(rows_to_df(rows), now)
    if len(closed) < MIN_CLOSED:
        if not rows:
            log.warning("scalper_lab_no_data", symbol=sym)
        return 0
    errors: list = []
    batch: list[dict] = []
    seen: set = set()
    for k in range(CATCH_UP):
        sub = closed.iloc[: len(closed) - k]       # causal: solo hasta la vela evaluada
        if len(sub) < MIN_CLOSED:
            break
        for ev in evaluate_signals(sub, p, errors):
            key = (ev["signal"], ev["direction"], ev["bar_open_time"])
            if key in seen:
                continue
            seen.add(key)
            batch.append({
                "symbol": sym, "signal": ev["signal"], "direction": ev["direction"],
                "bar_open_time": _iso(ev["bar_open_time"]), "entry": ev["entry"], "stop": ev["stop"],
                "target": ev["target"], "features": ev["features"], "params_version": pv,
            })
    if errors:
        for name, direction, msg in sorted(set(errors)):
            log.warning("scalper_lab_signal_error", symbol=sym, signal=name, direction=direction, error=msg)
    if not batch:
        return 0
    inserted = await db.upsert(TABLE, batch, on_conflict=ON_CONFLICT, ignore_duplicates=True)
    for r in inserted:
        log.info("scalper_lab_signal", symbol=sym, signal=r.get("signal"), direction=r.get("direction"),
                 bar=r.get("bar_open_time"))
    return len(inserted)


# ---------------------------------------------------------------- resolución (I/O)

def is_ripe(bar_open: pd.Timestamp, now: datetime) -> bool:
    """La señal ya puede resolverse: la vela t abrió hace al menos RESOLVE_AFTER_MIN minutos."""
    return pd.Timestamp(bar_open) <= pd.Timestamp(now) - pd.Timedelta(minutes=RESOLVE_AFTER_MIN)


def is_expired(bar_open: pd.Timestamp, now: datetime) -> bool:
    return pd.Timestamp(bar_open) <= pd.Timestamp(now) - pd.Timedelta(hours=NO_DATA_AFTER_H)


async def _load_unresolved(db, now: datetime) -> list[dict]:
    cutoff = (now - timedelta(minutes=RESOLVE_AFTER_MIN)).isoformat()
    q = (db.client.table(TABLE).select("id,symbol,signal,direction,bar_open_time,entry,stop,target")
         .is_("resolved_at", "null").lte("bar_open_time", cutoff).order("bar_open_time").limit(MAX_RESOLVE_ROWS))
    return q.execute().data or []


async def resolve_signals(now: datetime | None = None, *, market=None, db=None) -> int:
    """Resuelve señales pendientes con ≥ 65 min. Devuelve cuántas filas quedaron con `resolved_at`.
    Falta de datos => se reintenta; pasadas 24 h => outcome {"status": "no_data"}."""
    now = now or datetime.now(timezone.utc)
    if db is None:
        from src.core.db import get_db
        db = get_db()
    cfg, enabled, _wl = await _lab_config(db)
    if not enabled:
        return 0
    p = lab_params(cfg)
    rows = [r for r in await _load_unresolved(db, now) if is_ripe(pd.Timestamp(r["bar_open_time"]), now)]
    if not rows:
        return 0
    own_market = market is None
    done = 0
    try:
        if own_market:
            from src.data.market_crypto import CryptoMarketData
            market = CryptoMarketData()
        by_sym: dict[str, list[dict]] = {}
        for r in rows:
            by_sym.setdefault(r["symbol"], []).append(r)
        for sym, srows in by_sym.items():
            try:
                done += await _resolve_symbol(sym, srows, now, p, market, db)
            except Exception as e:
                log.warning("scalper_lab_resolve_failed", symbol=sym, error=str(e))
    finally:
        if own_market and market is not None:
            try:
                await market.close()
            except Exception as e:
                log.warning("scalper_lab_close_failed", error=str(e))
    return done


async def _resolve_symbol(sym: str, rows: list[dict], now: datetime, p: dict, market, db) -> int:
    """Por símbolo: una ventana de hasta 1000 velas desde la señal más vieja resuelve todas las que caen dentro;
    solo si la ventana se llena (señales muy viejas) se pide otra ventana más nueva (tope MAX_FETCH_PER_SYMBOL)."""
    pending = sorted(rows, key=lambda r: pd.Timestamp(r["bar_open_time"]))
    done = 0
    pv = params_version(p)
    for _ in range(MAX_FETCH_PER_SYMBOL):
        if not pending:
            break
        t0 = pd.Timestamp(pending[0]["bar_open_time"])
        since = int((t0 + pd.Timedelta(minutes=1)).timestamp() * 1000)
        raw = await market.fetch_ohlcv(sym, "1m", RESOLVE_FETCH_LIMIT, since=since)
        df = closed_only(rows_to_df(raw), now)
        covered_to = df["ts"].iloc[-1] if len(df) else None
        uncovered: list[dict] = []
        for r in pending:
            t = pd.Timestamp(r["bar_open_time"])
            if covered_to is None or t + pd.Timedelta(minutes=HORIZON_MIN) > covered_to:
                uncovered.append(r)
                if is_expired(t, now):
                    done += await _mark_no_data(db, r, now)
                continue
            after = df[df["ts"] > t].reset_index(drop=True)
            out = compute_outcome(int(r["direction"]), float(r["entry"]), float(r["stop"]), float(r["target"]),
                                  t, after, p)
            if out is None:
                # la ventana ya está cubierta por velas cerradas y aun así faltan velas: hueco de Binance que no
                # se va a llenar. Se marca ya para no trabar la cola (las más viejas se cargan primero).
                await db.update(TABLE, {"outcome": {"status": "gap"}, "resolved_at": now.isoformat()}, {"id": r["id"]})
                done += 1
                continue
            out["params_version"] = pv
            await db.update(TABLE, {"outcome": out, "resolved_at": now.isoformat()}, {"id": r["id"]})
            done += 1
            await asyncio.sleep(0)       # cede el loop (scalper_tick) entre escrituras
        if len(raw) < RESOLVE_FETCH_LIMIT:   # la ventana llegó hasta el presente: no hay más que pedir
            break
        pending = [r for r in uncovered if not is_expired(pd.Timestamp(r["bar_open_time"]), now)]
    return done


async def _mark_no_data(db, r: dict, now: datetime) -> int:
    await db.update(TABLE, {"outcome": {"status": "no_data"}, "resolved_at": now.isoformat()}, {"id": r["id"]})
    return 1

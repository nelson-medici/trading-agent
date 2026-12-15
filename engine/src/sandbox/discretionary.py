"""
Libro discrecional de IA (D1, preregistro engine/docs/prereg-d1-discrecional-ia-20261215.md).

Claude decide (activo, lado, entrada, stop, objetivo, tamaño, vencimiento) y registra cada decisión en `predictions`
(source='discretionary_claude', context.book='ai_discretionary') ANTES del resultado. Este módulo NO decide nada: solo
resuelve las decisiones con velas 5m CERRADAS y costos de perps, y escribe el resultado en `sandbox_trades`
(strategy_id='ai_discretionary'). Capital VIRTUAL propio (USD 100): no toca ledger, pools, Savings del portafolio ni
broker. `book.run` ignora este strategy_id (lo avanza solo este módulo).

Además, una vez por día UTC guarda velas 1d y 1w del universo en `ohlcv` para que la sesión diaria de Claude (en la nube,
sin acceso a Binance) pueda hacer la lectura top-down con SQL.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import pandas as pd
import structlog

from src.sandbox import book

log = structlog.get_logger()

STRATEGY_ID = "ai_discretionary"
SOURCE = "discretionary_claude"
CONFIG_KEY = "sandbox.discretionary"
BAR_MIN = 5
MAKER, TAKER, SLIP = book.MAKER, book.TAKER, book.SLIP
FUND_8H = 0.0001            # 0,01 % por cada 8 h abiertas, siempre como costo (conservador)
NO_DATA_GRACE = pd.Timedelta(hours=24)
MAX_PAGES = 12              # 12 × 1000 velas 5m ≈ 41 días de recuperación tras un apagón

DEFAULTS: dict = {
    "enabled": False,
    "capital_usd": 100.0,
    "savings_pct": 0.40,
    "max_gross_leverage": 3.0,
    "cache_symbols": [],     # velas 1d/1w que se guardan en ohlcv una vez por día UTC
}


# ------------------------------------------------------------------ decisiones (puro)

def _ts(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def parse_decision(p: dict) -> dict | None:
    """Fila de `predictions` -> decisión operable, o None si no es de este libro / es NO TRADE / está mal formada."""
    ctx = _ctx(p)
    if p.get("source") != SOURCE or ctx.get("book") != STRATEGY_ID or ctx.get("action") == "close":
        return None
    side = {"bullish": 1, "bearish": -1}.get(p.get("bias"))
    try:
        sl, tp = float(p["expected_stop"]), float(p["expected_target"])
        notional = float(ctx["notional_usd"])
        expires = _ts(ctx["expires_at"])
        entry = ctx.get("entry", "market")
        lim = float(ctx["limit_price"]) if entry == "limit" else None
        fill_by = _ts(ctx["fill_by"]) if entry == "limit" else None
    except (KeyError, TypeError, ValueError):
        return None
    decided = _ts(p["predicted_at"])
    if side is None or entry not in ("market", "limit") or notional <= 0 or expires <= decided:
        return None
    if fill_by is not None and fill_by <= decided:
        return None
    ref = lim if lim is not None else float(p["price_at_prediction"])
    # Coherencia: el stop contra el lado y el objetivo a favor, respecto de la entrada de referencia.
    if not (side * (tp - ref) > 0 and side * (ref - sl) > 0):
        return None
    return {"id": p["id"], "symbol": p["symbol"], "side": side, "entry": entry, "limit": lim, "fill_by": fill_by,
            "sl": sl, "tp": tp, "notional": notional, "expires": expires, "decided": decided}


def _ctx(p: dict) -> dict:
    c = p.get("context") or {}
    if isinstance(c, str):
        try:
            c = json.loads(c)
        except ValueError:
            return {}
    return c if isinstance(c, dict) else {}


def safe_parse(p: dict) -> dict | None:
    """parse_decision que nunca rompe el ciclo: una fila mal formada se ignora (y se registra en el log)."""
    try:
        return parse_decision(p)
    except Exception as e:
        log.warning("discretionary_bad_decision", id=p.get("id"), error=str(e)[:120])
        return None


def close_requests(preds: list[dict]) -> dict[str, pd.Timestamp]:
    """{id de la decisión: hora del pedido de cierre} (filas con context.action='close'; vale el primero)."""
    out: dict[str, pd.Timestamp] = {}
    for p in sorted(preds, key=lambda r: str(r.get("predicted_at"))):
        ctx = _ctx(p)
        if p.get("source") == SOURCE and ctx.get("book") == STRATEGY_ID and ctx.get("action") == "close":
            tid = ctx.get("target_id")
            if tid and tid not in out:
                try:
                    out[tid] = _ts(p["predicted_at"])
                except (KeyError, TypeError, ValueError):
                    continue
    return out


def new_row(dec: dict, dup_index: int = 0) -> dict:
    """signal_ts = hora de la decisión (+ dup_index µs si hay varias del mismo activo con la misma hora, solo para la
    unicidad de sandbox_trades: la resolución usa dec['decided']). El vínculo con la decisión es decision_id."""
    return {"strategy_id": STRATEGY_ID, "tf": "5m", "symbol": dec["symbol"], "side": dec["side"],
            "decision_id": dec["id"], "status": "pending",
            "signal_ts": dec["decided"] + pd.Timedelta(microseconds=dup_index), "last_bar_ts": None,
            "limit_price": dec["limit"] if dec["limit"] is not None else 0.0,
            "tp": dec["tp"], "sl": dec["sl"], "notional_usd": dec["notional"], "bars_waited": 0, "bars_held": 0}


def cost(entry_kind: str, exit_kind: str, hours_open: float) -> float:
    c_in = MAKER if entry_kind == "limit" else TAKER + SLIP
    c_out = MAKER if exit_kind == "tp" else TAKER + SLIP
    return c_in + c_out + FUND_8H * max(1, math.ceil(hours_open / 8))


def _close(t: dict, dec: dict, price: float, kind: str, bar_ts: pd.Timestamp, at_open: bool = False) -> dict:
    """exit_ts = APERTURA de la vela de salida (igual que book.py). Horas abiertas: hasta la apertura si salió a la
    apertura, si no hasta el cierre de la vela."""
    exit_ts = bar_ts
    end = bar_ts if at_open else bar_ts + pd.Timedelta(minutes=BAR_MIN)
    hours = (end - _ts(t["entry_ts"])).total_seconds() / 3600
    gross = t["side"] * (price - float(t["entry_price"])) / float(t["entry_price"])
    c = cost(dec["entry"], kind, hours)
    t.update(status="closed", exit_price=price, exit_reason=kind, exit_ts=exit_ts,
             gross_ret=gross, cost_ret=c, net_ret=gross - c)
    return t


def advance(t: dict, dec: dict, bars: pd.DataFrame, close_at: pd.Timestamp | None = None) -> dict:
    """Avanza una operación con velas 5m CERRADAS (columna ts = APERTURA de la vela), en orden. Puro: copia.

    Solo cuentan velas que abren en o después de la decisión y después de last_bar_ts. Reglas en el preregistro."""
    t = dict(t)
    d = int(t["side"])
    start = dec["decided"]
    for _, b in bars.iterrows():
        ts = _ts(b["ts"])
        if ts < start or (t.get("last_bar_ts") is not None and ts <= _ts(t["last_bar_ts"])):
            continue
        o, hi, lo, cl = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
        t["last_bar_ts"] = ts
        if t["status"] == "pending":
            if close_at is not None and ts >= close_at:
                t.update(status="cancelled", exit_reason="cierre_manual_sin_llenar")
                return t
            if dec["entry"] == "market":
                # Si la apertura ya está más allá del stop o del objetivo, la decisión era incoherente con el precio
                # real (referencia vieja): no se entra y queda registrada como cancelada.
                if (o <= dec["sl"] or o >= dec["tp"]) if d == 1 else (o >= dec["sl"] or o <= dec["tp"]):
                    t.update(status="cancelled", exit_reason="incoherente_al_entrar")
                    return t
                t.update(status="open", entry_price=o, entry_ts=ts, bars_held=0)
                # Entró a la apertura: toda la vela es posterior a la entrada (stop primero, objetivo si atraviesa).
            else:
                if ts >= dec["fill_by"]:
                    t.update(status="cancelled", exit_reason="sin_llenar")
                    return t
                t["bars_waited"] = int(t.get("bars_waited") or 0) + 1
                lim = dec["limit"]
                if not ((lo < lim) if d == 1 else (hi > lim)):
                    continue
                t.update(status="open", entry_price=lim, entry_ts=ts, bars_held=0)
                if (lo <= dec["sl"]) if d == 1 else (hi >= dec["sl"]):      # vela del llenado: solo el stop
                    return _close(t, dec, dec["sl"], "sl", ts)
                if ts + pd.Timedelta(minutes=BAR_MIN) >= dec["expires"]:
                    return _close(t, dec, cl, "time", ts)
                continue
        if t["status"] == "open":
            fresh = ts > _ts(t["entry_ts"])
            if close_at is not None and ts >= close_at and fresh:
                return _close(t, dec, o, "manual", ts, at_open=True)
            # Hueco: la vela abre más allá del stop / objetivo -> se ejecuta a la apertura (no al nivel).
            if fresh and ((o <= dec["sl"]) if d == 1 else (o >= dec["sl"])):
                return _close(t, dec, o, "sl", ts, at_open=True)
            if fresh and ((o >= dec["tp"]) if d == 1 else (o <= dec["tp"])):
                return _close(t, dec, dec["tp"], "tp", ts, at_open=True)   # límite en reposo: se llena al objetivo
            t["bars_held"] = int(t.get("bars_held") or 0) + 1
            if (lo <= dec["sl"]) if d == 1 else (hi >= dec["sl"]):
                return _close(t, dec, dec["sl"], "sl", ts)
            if (hi > dec["tp"]) if d == 1 else (lo < dec["tp"]):
                return _close(t, dec, dec["tp"], "tp", ts)
            if ts + pd.Timedelta(minutes=BAR_MIN) >= dec["expires"]:
                return _close(t, dec, cl, "time", ts)
    return t


def leverage_ok(dec: dict, open_notional: float, equity: float, cfg: dict) -> bool:
    return equity > 0 and open_notional + dec["notional"] <= float(cfg["max_gross_leverage"]) * equity + 1e-9


# ------------------------------------------------------------------ I/O

_STATE: dict = {}


def _df(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close"])
    df = pd.DataFrame(rows)[["ts", "open", "high", "low", "close"]]
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c])
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


async def bars_since(md, symbol: str, since: pd.Timestamp, now: datetime) -> pd.DataFrame:
    """Velas 5m CERRADAS desde `since` (apertura), paginando de a 1000."""
    frames, cur = [], since
    for _ in range(MAX_PAGES):
        df = _df(await md.fetch_ohlcv(symbol, "5m", limit=1000, since=int(cur.timestamp() * 1000)))
        if df.empty:
            break
        frames.append(df)
        last = _ts(df["ts"].iloc[-1])
        if len(df) < 1000 or last + pd.Timedelta(minutes=BAR_MIN) >= pd.Timestamp(now):
            break
        cur = last + pd.Timedelta(minutes=BAR_MIN)
    if not frames:
        return _df([])
    out = pd.concat(frames).drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    return book.closed(out, BAR_MIN, now)


async def cache_higher_tf(db, md, symbols: list[str], now: datetime) -> int:
    """Una vez por día UTC: velas 1d (400) y 1w (200) del universo en ohlcv (solo lectura de Binance)."""
    day = now.astimezone(timezone.utc).date().isoformat()
    if _STATE.get("cache_day") == day or not symbols:
        return 0
    n = 0
    for sym in symbols:
        for tf, lim in (("1d", 400), ("1w", 200)):
            span = pd.Timedelta(days=1 if tf == "1d" else 7)
            rows = [r for r in await md.fetch_ohlcv(sym, tf, limit=lim)
                    if _ts(r["ts"]) + span <= pd.Timestamp(now)]          # solo velas CERRADAS
            if rows:
                await db.upsert("ohlcv", [{k: r[k] for k in ("symbol", "timeframe", "ts", "open", "high", "low",
                                                              "close", "volume")} for r in rows],
                                on_conflict="symbol,timeframe,ts")
                n += len(rows)
    _STATE["cache_day"] = day
    return n


async def run(db, md, raw_cfg: dict | None, now: datetime | None = None) -> dict:
    cfg = {**DEFAULTS, **(raw_cfg or {})}
    if not cfg.get("enabled"):
        return {"skipped": "disabled"}
    now = now or datetime.now(timezone.utc)
    preds = await db.select("predictions", filters={"source": SOURCE})
    decisions = {d["id"]: d for d in (safe_parse(p) for p in preds) if d}
    closes = close_requests(preds)
    rows = await db.select(book.TABLE, filters={"strategy_id": STRATEGY_ID})
    by_dec_id = {r["decision_id"]: r for r in rows if r.get("decision_id")}
    used_ts = {(r["symbol"], _ts(r["signal_ts"])) for r in rows}
    daily = await db.select(book.DAILY_VIEW, columns=["day", "strategy_id", "pnl_usd", "savings_usd"],
                            filters={"strategy_id": STRATEGY_ID})
    summary = {"created": 0, "rejected": 0, "closed": 0, "advanced": 0}

    st = book.book_state(float(cfg["capital_usd"]), daily, 0, now)
    open_notional = sum(float(r["notional_usd"]) for r in rows if r["status"] in ("pending", "open"))
    for dec in sorted(decisions.values(), key=lambda d: (d["decided"], d["id"])):
        if dec["id"] in by_dec_id:
            continue
        k = 0
        while (dec["symbol"], dec["decided"] + pd.Timedelta(microseconds=k)) in used_ts:
            k += 1
        row = book._row(new_row(dec, k))
        ok = leverage_ok(dec, open_notional, st.trading_equity, cfg)
        if not ok:
            row.update(status="cancelled", exit_reason="rechazada_apalancamiento")
        try:
            ins = await db.insert(book.TABLE, row)
        except Exception as e:   # unicidad: ya registrada por otro ciclo
            log.info("discretionary_insert_skip", symbol=dec["symbol"], error=str(e)[:120])
            continue
        used_ts.add((dec["symbol"], dec["decided"] + pd.Timedelta(microseconds=k)))
        by_dec_id[dec["id"]] = {**row, "id": ins.get("id")}
        if ok:
            open_notional += dec["notional"]
            summary["created"] += 1
        else:
            summary["rejected"] += 1

    for did, t in by_dec_id.items():
        if t.get("status") not in ("pending", "open") or not t.get("id"):
            continue
        dec = decisions.get(did)
        if dec is None:
            continue
        since = _ts(t["last_bar_ts"]) + pd.Timedelta(minutes=BAR_MIN) if t.get("last_bar_ts") else dec["decided"].floor("5min")
        bars = await bars_since(md, dec["symbol"], since, now)
        if bars.empty:
            # Activo que NUNCA devolvió velas (no existe en Binance spot): una límite se cancela 24 h después de fill_by.
            # Una falla de red no alcanza: si alguna vez hubo velas (last_bar_ts), se espera a que vuelvan los datos.
            if (t["status"] == "pending" and not t.get("last_bar_ts") and dec["fill_by"] is not None
                    and pd.Timestamp(now) >= dec["fill_by"] + NO_DATA_GRACE):
                nt = {**t, "status": "cancelled", "exit_reason": "sin_datos"}
                await db.update(book.TABLE, {k: v for k, v in book._row(nt).items() if k != "id"}, {"id": t["id"]})
                summary["advanced"] += 1
            continue
        nt = advance(t, dec, bars, closes.get(did))
        if str(nt.get("last_bar_ts")) == str(t.get("last_bar_ts")) and nt["status"] == t["status"]:
            continue
        if nt["status"] == "closed":
            pnl, sav = book.settle(float(nt["net_ret"]), float(nt["notional_usd"]), float(cfg["savings_pct"]))
            nt.update(pnl_usd=pnl, savings_usd=sav)
            summary["closed"] += 1
        await db.update(book.TABLE, {k: v for k, v in book._row(nt).items() if k != "id"}, {"id": t["id"]})
        summary["advanced"] += 1

    try:
        summary["cached"] = await cache_higher_tf(db, md, list(cfg.get("cache_symbols") or []), now)
    except Exception as e:   # el caché no debe frenar la resolución
        log.warning("discretionary_cache_failed", error=str(e)[:200])
    return summary

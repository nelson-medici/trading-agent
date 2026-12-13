"""E13-S: sombra prospectiva del escalonado en capitulación BTC/ETH (solo escribe en e13_shadow_events y alerts).

Preregistro (manda): engine/docs/prereg-e13s-sombra-prospectiva-20261213.md (reglas idénticas al E13 v1.1).
La lógica de señal/tramos/costos es la del backtest: se IMPORTA de scripts/backtest_e13_ladder.py (por ruta de archivo,
independiente del cwd); aquí solo se agregan las variantes "con estado parcial" para eventos en curso.

Decisiones de interpretación (fijadas aquí):
  * shadow_start_ts = cierre de la última vela 1h cerrada en la primera corrida. Se persiste UNA vez en config
    key 'e13_shadow_start' (la opción más simple: sobrevive aunque el primer evento tarde meses) y se copia a cada fila.
    Se lee en este orden: mínimo de la tabla > config > se crea. Solo cuentan eventos con t1_cross_ts > start.
  * t1_cross_ts = apertura de la vela del cruce + 1 h. tranches[].cross_bar_ts = apertura de la vela del cruce del
    tramo; entry_ts = apertura de la vela de entrada (la siguiente). exit_ts = fin (cierre) de la vela de salida.
  * Un tramo cuya entrada cae en la vela futura (aún no cerrada) no se cuenta.
  * Un evento está 'closed' cuando cerraron el escalonado Y la base (a). Mientras tanto la fila se actualiza.
    Una fila 'closed' es inmutable: si la recomputación difiere, log.warning e13_shadow_mismatch y gana la guardada.
  * Cooldown: 72 h desde el fin del evento anterior (incluido el en curso), como find_events; los eventos con T1 anterior
    al start no se devuelven pero sí bloquean. Limitación: con 1000 velas z24 existe desde la 745ª, por lo que un evento
    previo anterior a esa zona no puede bloquear el cooldown (solo afecta a las primeras ~72 h tras el inicio).
"""
from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger()

CONFIG_KEY = "e13_shadow"
START_KEY = "e13_shadow_start"
TABLE = "e13_shadow_events"
LIMIT = 1000
DEFAULTS: dict = {"enabled": False, "symbols": ["BTC/USDT", "ETH/USDT"], "alloc_usd": 30.0}

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backtest_e13_ladder.py"
_spec = importlib.util.spec_from_file_location("_e13_backtest_ladder", _SCRIPT)
e13 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e13)

THRESHOLDS, HOLD, COOLDOWN, STOP, FEE = e13.THRESHOLDS, e13.HOLD, e13.COOLDOWN, e13.STOP, e13.FEE
_STATE: dict = {}  # cache en memoria del start (la fuente durable es la tabla/config)


# ------------------------------------------------------------------ lógica pura

def ladder_progress(o, l, c, z, i1: int) -> dict:
    """Idéntica a simulate_ladder, pero si se acaban las velas devuelve status 'open' con lo ejecutado hasta ahora."""
    n = len(c)
    sched: list[int] = []
    entries: list[tuple[int, float]] = []
    state = {"k": 0, "last": i1}

    def cross_check(ci: int) -> None:
        while state["k"] < len(THRESHOLDS) and z[ci] <= THRESHOLDS[state["k"]]:
            sched.append(ci + 1)
            state["k"] += 1
            state["last"] = ci

    cross_check(i1)
    j, mae = i1 + 1, 0.0
    while True:
        if j >= n:  # entradas programadas para j >= n aún no ocurrieron: no se cuentan
            return {"status": "open", "entry_idx": [i for i, _ in entries], "entries": [p for _, p in entries],
                    "exit_px": None, "exit_idx": None, "reason": None, "mae": mae, "last_cross": state["last"],
                    "event_end": state["last"] + HOLD}
        while sched and sched[0] == j:
            sched.pop(0)
            entries.append((j, float(o[j])))
        px = [p for _, p in entries]
        avg = e13._wavg(px)
        mae = min(mae, float(l[j]) / avg - 1)
        stop = avg * (1 - STOP)
        if l[j] <= stop:
            exit_px, reason = stop, "stop"
            break
        if j >= state["last"] + HOLD:
            exit_px, reason = float(c[j]), "tiempo"
            break
        cross_check(j)
        j += 1
    return {"status": "closed", "entry_idx": [i for i, _ in entries], "entries": px, "exit_px": exit_px, "exit_idx": j,
            "reason": reason, "mae": mae, "last_cross": state["last"], "event_end": state["last"] + HOLD}


def single_progress(o, l, c, i1: int) -> dict:
    """Base (a) como simulate_single, pero devuelve 'open' (con entrada y MAE hasta ahora) si faltan velas."""
    n = len(c)
    if i1 + 1 >= n:
        return {"status": "open", "entry": None, "exit_px": None, "reason": None, "mae": 0.0, "exit_idx": None}
    p, stop, mae = float(o[i1 + 1]), float(o[i1 + 1]) * (1 - STOP), 0.0
    for j in range(i1 + 1, min(n - 1, i1 + HOLD) + 1):
        mae = min(mae, float(l[j]) / p - 1)
        if l[j] <= stop:
            return {"status": "closed", "entry": p, "exit_px": stop, "reason": "stop", "mae": mae, "exit_idx": j}
        if j == i1 + HOLD:
            return {"status": "closed", "entry": p, "exit_px": float(c[j]), "reason": "tiempo", "mae": mae, "exit_idx": j}
    return {"status": "open", "entry": p, "exit_px": None, "reason": None, "mae": mae, "exit_idx": None}


def detect(df: pd.DataFrame, start_ts) -> list[dict]:
    """Eventos con T1 (cierre de la vela del cruce) > start_ts. df: velas 1h CERRADAS, índice = apertura UTC."""
    if len(df) == 0:
        return []
    start = pd.Timestamp(start_ts)
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    z = e13.z24(df["close"])
    o, l, c = df["open"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float)
    idx, hour = df.index, pd.Timedelta(hours=1)
    out, allowed = [], 0
    for i1 in np.nonzero(z <= THRESHOLDS[0])[0]:
        i1 = int(i1)
        if i1 < allowed:
            continue
        lad = ladder_progress(o, l, c, z, i1)
        allowed = lad["event_end"] + COOLDOWN  # bloquea aunque el evento quede antes del start
        t1 = idx[i1] + hour
        if t1 <= start:
            continue
        sg = single_progress(o, l, c, i1)
        tranches = [{"level": THRESHOLDS[k], "cross_bar_ts": idx[ei - 1].isoformat(), "entry_ts": idx[ei].isoformat(),
                     "entry_price": p} for k, (ei, p) in enumerate(zip(lad["entry_idx"], lad["entries"]))]
        ev = {"i1": i1, "t1_cross_ts": t1, "t1_z": float(z[i1]), "tranches": tranches, "ladder": lad, "single": sg,
              "status": "closed" if lad["status"] == "closed" and sg["status"] == "closed" else "open",
              "mae": lad["mae"], "last_bar_ts": idx[-1], "exit_ts": None, "exit_price": None, "exit_reason": None,
              "ret_deployed_net": None, "ret_alloc_net": None, "single_entry_price": sg["entry"],
              "single_exit_price": sg["exit_px"], "single_exit_reason": sg["reason"], "single_ret_net": None}
        if lad["status"] == "closed":
            ev.update(exit_ts=idx[lad["exit_idx"]] + hour, exit_price=lad["exit_px"], exit_reason=lad["reason"],
                      ret_deployed_net=e13.ladder_ret_deployed(lad["entries"], lad["exit_px"], FEE),
                      ret_alloc_net=e13.ladder_ret(lad["entries"], lad["exit_px"], FEE))
        if sg["status"] == "closed":
            ev["single_ret_net"] = e13.single_ret(sg["entry"], sg["exit_px"], FEE)
        if ev["status"] == "closed":
            ev["last_bar_ts"] = idx[max(lad["exit_idx"], sg["exit_idx"])]
        out.append(ev)
    return out


# ------------------------------------------------------------------ persistencia

def _ts(x) -> str | None:
    return None if x is None else pd.Timestamp(x).isoformat()


def to_row(ev: dict, alloc_usd: float) -> dict:
    per_tranche = alloc_usd / len(THRESHOLDS)
    ret = ev["ret_deployed_net"]
    pnl = ret * per_tranche * len(ev["tranches"]) if ret is not None and ev["tranches"] else None
    return {"t1_z": ev["t1_z"], "status": ev["status"], "tranches": ev["tranches"], "last_bar_ts": _ts(ev["last_bar_ts"]),
            "exit_ts": _ts(ev["exit_ts"]), "exit_price": ev["exit_price"], "exit_reason": ev["exit_reason"],
            "mae": ev["mae"], "ret_deployed_net": ret, "ret_alloc_net": ev["ret_alloc_net"],
            "single_entry_price": ev["single_entry_price"], "single_exit_price": ev["single_exit_price"],
            "single_exit_reason": ev["single_exit_reason"], "single_ret_net": ev["single_ret_net"],
            "virtual_alloc_usd": alloc_usd, "pnl_usd": pnl}


def _pct(x) -> str:
    return "n/d" if x is None else f"{x * 100:+.2f} %"


async def _alert(db, title: str, message: str, meta: dict) -> None:
    try:
        await db.insert("alerts", {"level": "info", "category": "research", "title": title, "message": message,
                                   "metadata": meta})
    except Exception as e:  # noqa: BLE001  una alerta fallida no rompe el ciclo
        log.error("e13_shadow_alert_failed", error=str(e))


def _meta(symbol: str, ev: dict) -> dict:
    return {"experiment": "e13-shadow", "symbol": symbol, "t1_cross_ts": _ts(ev["t1_cross_ts"]), "t1_z": ev["t1_z"],
            "status": ev["status"], "tranches": len(ev["tranches"]), "exit_reason": ev["exit_reason"],
            "ret_deployed_net": ev["ret_deployed_net"], "single_ret_net": ev["single_ret_net"], "mae": ev["mae"]}


async def _get_start(db, now: datetime) -> pd.Timestamp:
    if "start" in _STATE:
        return _STATE["start"]
    rows = await db.select(TABLE)
    starts = [pd.Timestamp(r["shadow_start_ts"]) for r in rows if r.get("shadow_start_ts")]
    start = min(starts) if starts else None
    if start is None:
        cfg = await db.select("config", filters={"key": START_KEY})
        if cfg:
            start = pd.Timestamp((cfg[0].get("value") or {}).get("start"))
    if start is None:
        start = pd.Timestamp(now).floor("h")  # cierre de la última vela 1h cerrada
        try:
            await db.insert("config", {"key": START_KEY, "value": {"start": start.isoformat()}, "category": "research",
                                       "description": "Inicio de la sombra E13-S (primera corrida); no editar"})
        except Exception as e:  # noqa: BLE001  carrera: otro ciclo ya lo guardó
            again = await db.select("config", filters={"key": START_KEY})
            if not again:
                raise
            start = pd.Timestamp((again[0].get("value") or {}).get("start"))
            log.info("e13_shadow_start_exists", error=str(e))
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    _STATE["start"] = start
    return start


async def run(db, md, raw_cfg: dict | None, now: datetime | None = None) -> dict:
    from src.sandbox import book  # solo conversión/filtro de velas (lectura)
    cfg = {**DEFAULTS, **(raw_cfg or {})}
    if not cfg.get("enabled"):
        return {"skipped": "disabled"}
    now = now or datetime.now(timezone.utc)
    alloc = float(cfg["alloc_usd"])
    start = await _get_start(db, now)
    summary: dict = {"start": start.isoformat(), "inserted": 0, "updated": 0, "closed": 0, "mismatch": 0, "symbols": {}}
    for sym in cfg["symbols"]:
        df = book.closed(book._df(await md.fetch_ohlcv(sym, "1h", limit=LIMIT)), 60, now)
        if df.empty:
            summary["symbols"][sym] = {"bars": 0}
            continue
        df = df.set_index("ts")
        events = detect(df, start)
        stored = {pd.Timestamp(r["t1_cross_ts"]): r for r in await db.select(TABLE, filters={"symbol": sym})}
        for ev in events:
            row = to_row(ev, alloc)
            cur = stored.get(ev["t1_cross_ts"])
            if cur is None:
                await db.insert(TABLE, {"shadow_start_ts": start.isoformat(), "symbol": sym,
                                        "t1_cross_ts": _ts(ev["t1_cross_ts"]), **row})
                summary["inserted"] += 1
                await _alert(db, f"[E13] evento abierto {sym}",
                             f"[E13] evento abierto {sym}: T1 {_ts(ev['t1_cross_ts'])} z {ev['t1_z']:.2f}, "
                             f"{len(ev['tranches'])} tramo(s) ejecutado(s)", _meta(sym, ev))
                if ev["status"] == "closed":
                    summary["closed"] += 1
                    await _alert_closed(db, sym, ev)
            elif cur["status"] == "open":
                await db.update(TABLE, {**row, "updated_at": now.isoformat()}, {"id": cur["id"]})
                summary["updated"] += 1
                if ev["status"] == "closed":
                    summary["closed"] += 1
                    await _alert_closed(db, sym, ev)
            else:  # cerrada: inmutable
                if _differs(cur, row):
                    summary["mismatch"] += 1
                    log.warning("e13_shadow_mismatch", symbol=sym, t1=_ts(ev["t1_cross_ts"]),
                                stored_exit=cur.get("exit_price"), new_exit=row["exit_price"],
                                stored_ret=cur.get("ret_deployed_net"), new_ret=row["ret_deployed_net"])
        summary["symbols"][sym] = {"bars": len(df), "events": len(events)}
    return summary


async def _alert_closed(db, sym: str, ev: dict) -> None:
    await _alert(db, f"[E13] evento cerrado {sym}",
                 f"[E13] evento cerrado {sym} T1 {_ts(ev['t1_cross_ts'])}: escalonado {_pct(ev['ret_deployed_net'])} "
                 f"vs entrada única {_pct(ev['single_ret_net'])} ({ev['exit_reason']})", _meta(sym, ev))


def _differs(cur: dict, new: dict) -> bool:
    for k in ("exit_price", "ret_deployed_net"):
        a, b = cur.get(k), new.get(k)
        if a is None or b is None:
            if a is not b:
                return True
        elif abs(float(a) - float(b)) > 1e-9 * max(1.0, abs(float(a))):
            return True
    return False

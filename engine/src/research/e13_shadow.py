"""E13-S: sombra prospectiva del escalonado en capitulación BTC/ETH (solo escribe en e13_shadow_events y alerts).

Preregistro (manda): engine/docs/prereg-e13s-sombra-prospectiva-20261213.md (reglas idénticas al E13 v1.1).
La lógica de señal/tramos/costos es la del backtest: se IMPORTA de scripts/backtest_e13_ladder.py (por ruta de archivo,
independiente del cwd); aquí solo se agregan las variantes "con estado parcial" para eventos en curso.

Decisiones de interpretación (fijadas aquí):
  * shadow_start_ts = cierre de la última vela 1h cerrada en la primera corrida. Se persiste UNA vez en config
    key 'e13_shadow_start' (la opción más simple: sobrevive aunque el primer evento tarde meses) y se copia a cada fila.
    Se lee en este orden: mínimo de la tabla > config > se crea. Solo cuentan eventos con t1_cross_ts > start.
  * t1_cross_ts = apertura de la vela del cruce + 1 h. tranches[].cross_bar_ts = apertura de la vela del cruce del
    tramo; entry_ts = apertura de la vela de entrada (la siguiente). exit_ts, single_exit_ts y last_bar_ts = CIERRE de
    la vela correspondiente (apertura + 1 h).
  * Un tramo cuya entrada cae en la vela futura (aún no cerrada) no se cuenta.
  * Un evento está 'closed' cuando cerraron el escalonado Y la base (a). Mientras tanto la fila se actualiza.
    Una fila 'closed' es inmutable (también por trigger en la base): si la recomputación difiere, log.warning
    e13_shadow_mismatch y gana la guardada.
  * Ventana: ~2000 velas 1h (dos pedidos de 1000). z24 necesita 720 velas de historia, así que solo es válido en las
    últimas ~1280 (~53 días): esa es la zona detectable.
  * Cooldown: la TABLA es la autoridad. event_end_ts = apertura de la vela del último cruce + HOLD h, que es exactamente
    `event_end = last_cross + HOLD` (en índices) del backtest: allowed = event_end + COOLDOWN equivale a
    apertura(i1) >= event_end_ts + COOLDOWN h. run() calcula blocked_until = máx(event_end_ts + COOLDOWN) de las filas
    guardadas del símbolo y detect() no abre eventos cuya vela de cruce abra antes (además del cooldown interno de la
    ventana, que cubre a los eventos previos al start, no guardados). Aparte, no se inserta ningún evento nuevo cuyo T1
    caiga en [t1, event_end_ts + COOLDOWN] de una fila guardada (ni al revés).
  * Caída larga del motor: una fila 'open' cuyo T1 ya salió de la zona detectable no se puede recomputar: no se toca y
    se emite UNA alerta research warning (marca stale_alerted_at en la fila).
  * Ancla exacta (reemplaza a MAX_REACH): todo cruce de cualquier tramo exige z <= -3 (los umbrales son -3, -4,5, -6).
    Si hay una racha de QUIET = HOLD + COOLDOWN = 144 velas consecutivas, todas con z24 válido y > -3, que ocupa las
    velas s..a-1 (a = s + 144), cualquier evento anterior tuvo su último cruce L <= s-1 (no hay cruces en la racha), su
    fin es L + HOLD y `allowed = L + HOLD + COOLDOWN = L + 144 <= s + 143 = a - 1`, o sea que bloquea a lo sumo hasta la
    vela a-2 incluida: ningún evento previo bloquea velas >= a (143 velas bastarían; se usan 144 por margen). Por lo
    tanto la cadena de cooldowns calculada en la ventana desde `a` es EXACTAMENTE la de la historia completa
    (find_events), por largos que sean los encadenamientos. `detect` toma la PRIMERA ancla de la ventana, recorre la
    cadena solo desde ahí y no emite eventos NUEVOS con T1 anterior (vela de cruce < a); sin ancla no emite eventos
    nuevos. Las filas `known` se recomputan siempre: las de vela de cruce < a, de forma aislada desde su propio T1 (su
    resultado depende solo de sus velas, no de la cadena) y sin entrar en ella; las filas guardadas siguen siendo
    autoridad del cooldown (blocked_until / _conflicts).
  * Hueco tras caída: el rango perdido es [última vela procesada guardada (archivo local engine/data/e13_shadow_state.json,
    NO la tabla config, que tiene trigger de auditoría; ausente/corrupto = sin dato y sin alerta), ancla a): cualquier
    evento con vela de cruce ahí se pierde y nunca se rellena ni se adivina. Si hay hueco se emite UNA alerta research
    'warn' (nivel que cuentan unacked_alerts y el portal) con ese rango exacto. Sin ancla no se registra nada, se
    loguea warning y no se avanza la última vela, de modo que el hueco se alerta al recuperar un ancla.
  * Pin de reglas: las constantes preregistradas están hardcodeadas aquí; si el script de backtest no coincide
    (umbrales, HOLD, COOLDOWN, STOP, FEE, σ 720) run() no escribe nada y devuelve {"skipped": "rules_mismatch"}.
"""
from __future__ import annotations

import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger()

CONFIG_KEY = "e13_shadow"
START_KEY = "e13_shadow_start"
TABLE = "e13_shadow_events"
LIMIT = 1000          # velas por pedido (máximo de Binance)
N_REQUESTS = 2        # 2 pedidos -> ~2000 velas 1h
STATE_FILE = Path(__file__).resolve().parents[2] / "data" / "e13_shadow_state.json"  # engine/data: ignorado por git
# Reglas preregistradas (prereg E13 v1.1 / E13-S): fijas aquí; el script de backtest debe coincidir.
PIN_THRESHOLDS, PIN_HOLD, PIN_COOLDOWN, PIN_STOP, PIN_FEE, PIN_SIGMA_WINDOW = (-3.0, -4.5, -6.0), 72, 72, 0.18, 0.002, 720
DEFAULTS: dict = {"enabled": False, "symbols": ["BTC/USDT", "ETH/USDT"], "alloc_usd": 30.0}

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backtest_e13_ladder.py"
_spec = importlib.util.spec_from_file_location("_e13_backtest_ladder", _SCRIPT)
e13 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e13)

THRESHOLDS, HOLD, COOLDOWN, STOP, FEE = e13.THRESHOLDS, e13.HOLD, e13.COOLDOWN, e13.STOP, e13.FEE
QUIET = HOLD + COOLDOWN  # 144 velas quietas (z válido y > THRESHOLDS[0]) forman el ancla: ver docstring


def rules_mismatches() -> list[str]:
    """Diferencias entre las reglas preregistradas y las del script de backtest importado (lista vacía = ok)."""
    bad = []
    for name, pin in (("THRESHOLDS", PIN_THRESHOLDS), ("HOLD", PIN_HOLD), ("COOLDOWN", PIN_COOLDOWN),
                      ("STOP", PIN_STOP), ("FEE", PIN_FEE)):
        for where, val in (("script", getattr(e13, name)), ("local", globals()[name])):
            if (tuple(val) != pin) if isinstance(pin, tuple) else (val != pin):
                bad.append(f"{name} {where}={val!r} preregistrado={pin!r}")
    try:  # ventana de σ: se verifica por comportamiento (z24 del script vs referencia con 720)
        rng = np.random.default_rng(0)
        close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 900))))
        lc = np.log(close)
        ref = (lc.diff(24) / (lc.diff().rolling(PIN_SIGMA_WINDOW).std() * np.sqrt(24))).to_numpy()
        got = e13.z24(close)
        if not np.allclose(ref, got, equal_nan=True) or not np.isnan(got[PIN_SIGMA_WINDOW - 1]) \
                or np.isnan(got[PIN_SIGMA_WINDOW]):
            bad.append(f"ventana sigma != {PIN_SIGMA_WINDOW}")
    except Exception as e:  # noqa: BLE001
        bad.append(f"z24 no verificable: {e}")
    try:  # funciones de retorno/costo: comportamiento contra valores calculados a mano
        checks = (("_wavg([100,50])", e13._wavg([100.0, 50.0]), 200 / 3),                       # media armónica
                  ("ladder_ret_deployed", e13.ladder_ret_deployed([100.0, 50.0], 110.0, 0.002), 0.648),  # (0,098+1,198)/2
                  ("ladder_ret", e13.ladder_ret([100.0, 50.0], 110.0, 0.002), 0.432),           # 1,296/3
                  ("single_ret", e13.single_ret(100.0, 110.0, 0.002), 0.098))
        for name, got_v, want in checks:
            if not abs(got_v - want) < 1e-9:
                bad.append(f"{name}={got_v!r} esperado={want!r}")
    except Exception as e:  # noqa: BLE001
        bad.append(f"funciones de retorno no verificables: {e}")
    return bad


_IMPORT_MISMATCH = rules_mismatches()
if _IMPORT_MISMATCH:
    log.error("e13_shadow_rules_mismatch", detail=_IMPORT_MISMATCH)

_MISMATCH_LOGGED: set = set()  # (símbolo, T1) ya logueados como e13_shadow_mismatch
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


def find_anchor(z) -> int | None:
    """Índice `a` de la PRIMERA ancla: fin (exclusivo) de la primera racha de QUIET velas consecutivas con z24 válido y
    > THRESHOLDS[0]. None si no hay (ver docstring del módulo). a puede ser len(z) (racha al final de la ventana)."""
    run = 0
    for i, v in enumerate(z):
        run = run + 1 if v > THRESHOLDS[0] else 0  # NaN > x es False: z inválido corta la racha
        if run >= QUIET:
            return i + 1
    return None


def _build_event(df, z, o, l, c, i1: int) -> dict:
    idx, hour = df.index, pd.Timedelta(hours=1)
    lad = ladder_progress(o, l, c, z, i1)
    sg = single_progress(o, l, c, i1)
    tranches = [{"level": THRESHOLDS[k], "cross_bar_ts": idx[ei - 1].isoformat(), "entry_ts": idx[ei].isoformat(),
                 "entry_price": p} for k, (ei, p) in enumerate(zip(lad["entry_idx"], lad["entries"]))]
    ev = {"i1": i1, "t1_cross_ts": idx[i1] + hour, "t1_z": float(z[i1]), "tranches": tranches, "ladder": lad,
          "single": sg,
          "status": "closed" if lad["status"] == "closed" and sg["status"] == "closed" else "open",
          "event_end_ts": idx[lad["last_cross"]] + HOLD * hour, "single_exit_ts": None,
          "mae": lad["mae"], "last_bar_ts": idx[-1] + hour, "exit_ts": None, "exit_price": None, "exit_reason": None,
          "ret_deployed_net": None, "ret_alloc_net": None, "single_entry_price": sg["entry"],
          "single_exit_price": sg["exit_px"], "single_exit_reason": sg["reason"], "single_ret_net": None}
    if lad["status"] == "closed":
        ev.update(exit_ts=idx[lad["exit_idx"]] + hour, exit_price=lad["exit_px"], exit_reason=lad["reason"],
                  ret_deployed_net=e13.ladder_ret_deployed(lad["entries"], lad["exit_px"], FEE),
                  ret_alloc_net=e13.ladder_ret(lad["entries"], lad["exit_px"], FEE))
    if sg["status"] == "closed":
        ev["single_ret_net"] = e13.single_ret(sg["entry"], sg["exit_px"], FEE)
        ev["single_exit_ts"] = idx[sg["exit_idx"]] + hour
    if ev["status"] == "closed":
        ev["last_bar_ts"] = idx[max(lad["exit_idx"], sg["exit_idx"])] + hour
    return ev


def detect(df: pd.DataFrame, start_ts, blocked_until=None, known=None) -> list[dict]:
    """Eventos con T1 (cierre de la vela del cruce) > start_ts. df: velas 1h CERRADAS, índice = apertura UTC.
    blocked_until: no abre eventos cuya vela de cruce abra antes (cooldown de las filas guardadas); `known`: T1 de
    eventos ya guardados, exentos del bloqueo y de la regla del ancla (se recomputan).
    La cadena de cooldowns se recorre solo desde la primera ancla `a` (ver docstring del módulo); no se emiten eventos
    NUEVOS con vela de cruce < a, y sin ancla no se emite ninguno. Las filas `known` con vela de cruce < a (o sin ancla)
    se recomputan de forma aislada desde su propio T1, fuera de la cadena."""
    if len(df) == 0:
        return []
    blk = None if blocked_until is None else _utc(blocked_until)
    known = {_utc(k) for k in (known or ())}
    start = _utc(start_ts)
    z = e13.z24(df["close"])
    o, l, c = df["open"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float)
    idx, hour = df.index, pd.Timedelta(hours=1)
    anchor = find_anchor(z)
    out: list[dict] = []
    if anchor is not None:
        allowed = anchor
        for i1 in np.nonzero(z <= THRESHOLDS[0])[0]:
            i1 = int(i1)
            if i1 < allowed:
                continue
            t1 = idx[i1] + hour
            if blk is not None and idx[i1] < blk and t1 not in known:
                continue
            lad = ladder_progress(o, l, c, z, i1)
            allowed = lad["event_end"] + COOLDOWN  # bloquea aunque el evento quede antes del start
            if t1 <= start:
                continue
            out.append(_build_event(df, z, o, l, c, i1))
    have = {e["t1_cross_ts"] for e in out}
    for t1 in sorted(known - have):  # filas guardadas fuera de la cadena: recomputo aislado (no depende de la cadena)
        pos = idx.get_indexer([t1 - hour])[0]
        if pos < 0 or (anchor is not None and pos >= anchor) or not z[pos] <= THRESHOLDS[0]:
            continue
        out.append(_build_event(df, z, o, l, c, int(pos)))
    out.sort(key=lambda e: e["i1"])
    return out


# ------------------------------------------------------------------ persistencia

def _utc(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _ts(x) -> str | None:
    return None if x is None else pd.Timestamp(x).isoformat()


def to_row(ev: dict, alloc_usd: float) -> dict:
    per_tranche = alloc_usd / len(THRESHOLDS)
    ret = ev["ret_deployed_net"]
    pnl = ret * per_tranche * len(ev["tranches"]) if ret is not None and ev["tranches"] else None
    return {"t1_z": ev["t1_z"], "status": ev["status"], "tranches": ev["tranches"], "last_bar_ts": _ts(ev["last_bar_ts"]),
            "exit_ts": _ts(ev["exit_ts"]), "single_exit_ts": _ts(ev["single_exit_ts"]),
            "event_end_ts": _ts(ev["event_end_ts"]), "exit_price": ev["exit_price"], "exit_reason": ev["exit_reason"],
            "mae": ev["mae"], "ret_deployed_net": ret, "ret_alloc_net": ev["ret_alloc_net"],
            "single_entry_price": ev["single_entry_price"], "single_exit_price": ev["single_exit_price"],
            "single_exit_reason": ev["single_exit_reason"], "single_ret_net": ev["single_ret_net"],
            "virtual_alloc_usd": alloc_usd, "pnl_usd": pnl}


def _pct(x) -> str:
    return "n/d" if x is None else f"{x * 100:+.2f} %"


async def _alert(db, title: str, message: str, meta: dict, level: str = "info") -> None:
    try:
        await db.insert("alerts", {"level": level, "category": "research", "title": title, "message": message,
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


async def fetch_window(md, sym: str) -> list[dict]:
    """~N_REQUESTS*LIMIT velas 1h: el último pedido y los anteriores con `since` (sin traslape garantizado; se deduplica)."""
    rows = list(await md.fetch_ohlcv(sym, "1h", limit=LIMIT))
    for _ in range(N_REQUESTS - 1):
        if not rows:
            break
        oldest = min(pd.Timestamp(r["ts"]) for r in rows)
        since = int((_utc(oldest) - pd.Timedelta(hours=LIMIT)).timestamp() * 1000)
        older = await md.fetch_ohlcv(sym, "1h", limit=LIMIT, since=since)
        if not older:
            break
        rows = list(older) + rows
    return rows


def _blocked_until(rows: list[dict]) -> pd.Timestamp | None:
    ends = [_utc(r["event_end_ts"]) + COOLDOWN * pd.Timedelta(hours=1) for r in rows if r.get("event_end_ts")]
    return max(ends) if ends else None


def _conflicts(ev: dict, rows: list[dict]) -> bool:
    """T1 del evento nuevo dentro de [t1, event_end+COOLDOWN] de una fila guardada, o un T1 guardado dentro del suyo."""
    hour, cd = pd.Timedelta(hours=1), COOLDOWN * pd.Timedelta(hours=1)
    for r in rows:
        if not r.get("event_end_ts"):
            continue
        t1r, endr = _utc(r["t1_cross_ts"]), _utc(r["event_end_ts"])
        if t1r <= ev["t1_cross_ts"] and ev["t1_cross_ts"] - hour < endr + cd:
            return True
        if ev["t1_cross_ts"] <= t1r and t1r - hour < ev["event_end_ts"] + cd:
            return True
    return False


def _load_lastbar() -> dict:
    """Última vela procesada por símbolo (archivo local). Ausente o corrupto = sin dato."""
    try:
        data = json.loads(Path(STATE_FILE).read_text())
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_lastbar(value: dict) -> None:
    """Escritura atómica (tmp + replace); un fallo no rompe el ciclo."""
    try:
        path = Path(STATE_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(value, sort_keys=True))
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        log.error("e13_shadow_lastbar_failed", error=str(e))


async def run(db, md, raw_cfg: dict | None, now: datetime | None = None) -> dict:
    from src.sandbox import book  # solo conversión/filtro de velas (lectura)
    cfg = {**DEFAULTS, **(raw_cfg or {})}
    if not cfg.get("enabled"):
        return {"skipped": "disabled"}
    bad = rules_mismatches()
    if bad:
        log.error("e13_shadow_rules_mismatch", detail=bad)
        return {"skipped": "rules_mismatch"}
    now = now or datetime.now(timezone.utc)
    alloc = float(cfg["alloc_usd"])
    start = await _get_start(db, now)
    lastbar = _load_lastbar()
    new_lastbar = dict(lastbar)
    hour = pd.Timedelta(hours=1)
    summary: dict = {"start": start.isoformat(), "inserted": 0, "updated": 0, "closed": 0, "mismatch": 0, "stale": 0,
                     "skipped_cooldown": 0, "gap_alerts": 0, "symbols": {}}
    for sym in cfg["symbols"]:
        df = book.closed(book._df(await fetch_window(md, sym)), 60, now)
        if df.empty:
            summary["symbols"][sym] = {"bars": 0}
            continue
        df = df.set_index("ts")
        anchor = find_anchor(e13.z24(df["close"]))
        last_close = df.index[-1] + hour
        rows = await db.select(TABLE, filters={"symbol": sym})
        stored = {_utc(r["t1_cross_ts"]): r for r in rows}
        events = detect(df, start, blocked_until=_blocked_until(rows), known=set(stored))
        for ev in events:
            row = to_row(ev, alloc)
            cur = stored.get(ev["t1_cross_ts"])
            if cur is None:
                if _conflicts(ev, rows):
                    summary["skipped_cooldown"] += 1
                    log.warning("e13_shadow_cooldown_conflict", symbol=sym, t1=_ts(ev["t1_cross_ts"]))
                    continue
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
                    if (sym, ev["t1_cross_ts"]) not in _MISMATCH_LOGGED:  # una sola vez por fila y proceso
                        _MISMATCH_LOGGED.add((sym, ev["t1_cross_ts"]))
                        log.warning("e13_shadow_mismatch", symbol=sym, t1=_ts(ev["t1_cross_ts"]),
                                    stored_exit=cur.get("exit_price"), new_exit=row["exit_price"],
                                    stored_ret=cur.get("ret_deployed_net"), new_ret=row["ret_deployed_net"])
        seen = {ev["t1_cross_ts"] for ev in events}
        for r in rows:  # abiertas que ya no se pueden recomputar (T1 fuera de la zona detectable): no se tocan
            if r["status"] == "open" and _utc(r["t1_cross_ts"]) not in seen:
                summary["stale"] += 1
                if not r.get("stale_alerted_at"):
                    await _alert(db, "[E13] evento abierto sin datos para cerrarlo",
                                 f"[E13] evento abierto sin datos para cerrarlo {sym}: T1 {_ts(r['t1_cross_ts'])} ya no está "
                                 f"en la ventana detectable (motor caído demasiado tiempo); la fila queda abierta, "
                                 f"sin tocar, para resolución manual", {"experiment": "e13-shadow", "symbol": sym,
                                                                      "row_id": r["id"], "t1_cross_ts": _ts(r["t1_cross_ts"])},
                                 level="warn")
                    await db.update(TABLE, {"stale_alerted_at": now.isoformat()}, {"id": r["id"]})
        if anchor is None:  # sin ancla (ventana corta / sin racha quieta): no se registran eventos nuevos
            log.warning("e13_shadow_no_anchor", symbol=sym, bars=len(df), needed=PIN_SIGMA_WINDOW + QUIET)
        else:
            anchor_ts = df.index[anchor] if anchor < len(df) else last_close
            prev = lastbar.get(sym)
            # rango perdido [max(última vela procesada, start), ancla): sin dato previo (primera corrida) arranca en start
            prev = _ts(max(_utc(prev), start)) if prev else _ts(start)
            if _utc(prev) < anchor_ts:
                summary["gap_alerts"] += 1
                await _alert(db, f"[E13] hueco de velas sin observar {sym}",
                             f"[E13] {sym}: en el rango [{_ts(_utc(prev))}, {_ts(anchor_ts)}) los eventos NO se registran "
                             f"(se pierden; motor caído o ventana corta: sin ancla de {QUIET} velas quietas). "
                             f"Nunca se rellenan ni se adivinan",
                             {"experiment": "e13-shadow", "symbol": sym, "from": _ts(_utc(prev)),
                              "to": _ts(anchor_ts)}, level="warn")
            new_lastbar[sym] = _ts(last_close)
        summary["symbols"][sym] = {"bars": len(df), "events": len(events)}
    if new_lastbar != lastbar:
        _save_lastbar(new_lastbar)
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

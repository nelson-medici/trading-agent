"""
Sandbox de perps simulado (E27): opera todos los días con capital VIRTUAL propio, separado del portafolio operativo.

Por qué existe (pedido de Nelson, 2026-12-10): el sistema "no opera" porque todo lo que perdía quedó en sombra. El
sandbox es el ámbito experimental de las instrucciones del proyecto: capital virtual independiente, libertad para operar
candidatas sin validar y medir prospectivamente. NO toca el ledger, los pools, Savings del portafolio ni el broker:
solo escribe en `sandbox_trades` (migración 024). Su "savings" es un balde interno del propio sandbox.

Reglas (las mismas que el backtest research/e27/e27.js; preregistro engine/docs/prereg-e27-*.md):
  régimen  : R1 = +1 si cierre diario > SMA200 diaria y cierre 4h > EMA50 4h; −1 si ambos debajo; si no, 0.
             R0 = sin filtro (ambos lados).
  gatillos : P1/P2 = cierre a k·ATR14 de la EMA20 contra el lado (k=1/2); P3 = RSI7 < 20 / > 80; C1 = ruptura de 12.
  entrada  : límite al cierre de la vela de señal, válida 3 velas; se llena solo si el precio la ATRAVIESA.
  salida   : TP = a·ATR (límite maker, se llena si se atraviesa); SL = b·ATR (mercado); time stop 48 velas.
             En la vela del llenado solo cuenta el SL. Si SL y TP caen en la misma vela, gana el SL.
  costos   : perps VIP0: maker 0,02 %, taker 0,05 % + slippage 0,02 % en salidas a mercado, funding fijo 0,005 %.
E30 "atrapa-mechas" (trig = "W1", preregistro engine/docs/prereg-e28-e29-bots-funding-grilla-20261210.md,
pasó desarrollo y holdout el 2026-12-10): compra límite resting a d (def. 5 %) bajo el cierre de hace 12 velas 5m; si la
última vela cerrada abrió por encima del nivel y su mínimo lo atravesó, la operación queda abierta AL NIVEL en esa vela.
Sin TP ni SL: sale a mercado por time stop a las 48 velas (4 h), costo maker + taker + slippage + funding. Solo largos.
E33 "régimen" (trig = "SMA", tf = "1d", preregistro engine/docs/prereg-e33-sandbox-regimen-btc-20261215.md, validado en
holdout 2023-07→2026-12): largo SPOT mientras el cierre diario > SMA(n) (def. 100); sale a mercado al primer cierre diario
que no está por encima de la SMA. Entra al cierre de la vela que cumple la condición. Costo spot taker 0,10 % + slippage
0,02 % por lado; sin TP, SL, time stop ni funding.
Cada estrategia es un libro aparte con su propio capital virtual (`capital_usd` de la estrategia, o el global):
una no frena ni financia a otra. Controles diarios por libro (día UTC): sin entradas nuevas si el P&L realizado del
día ≤ −daily_loss_limit_pct o ≥ +daily_profit_lock_pct del capital de trading al inicio del día, o con max_open
abiertas. Tamaño = notional_pct × capital de trading (compuesto). 40 % de cada ganancia neta va al balde savings del
libro (sale del capital de trading).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger()

TABLE = "sandbox_trades"
DAILY_VIEW = "v_sandbox_daily"        # P&L y savings por (día UTC, estrategia): sin el tope de 1000 filas
LAST_END_VIEW = "v_sandbox_last_end"  # última vela procesada de operaciones terminadas por (estrategia, símbolo)
CONFIG_KEY = "sandbox.book"
EXTERNAL_BOOKS = frozenset({"ai_discretionary"})

MAKER = 0.0002
TAKER = 0.0005
SLIP = 0.0002
FUND = 0.00005
FILL_BARS = 3
TIME_STOP_BARS = 48
TF_MINUTES = {"5m": 5, "1h": 60, "4h": 240, "1d": 1440}
SPOT_TAKER = 0.001
SPOT_SLIP = 0.0002
REGIME_SMA_DEFAULT = 100

DEFAULTS: dict = {
    "enabled": False,
    "capital_usd": 400.0,
    "notional_pct": 0.10,
    "max_open": 12,
    "daily_loss_limit_pct": 0.03,
    "daily_profit_lock_pct": 0.03,
    "savings_pct": 0.40,
    "strategies": [],          # [{"id","tf","rmode","trig","a","b","universe":[...]}]
}


# ------------------------------------------------------------------ indicadores (puros)

def ema(x: pd.Series, p: int) -> pd.Series:
    """EMA sembrada en el primer valor; NaN en las primeras p-1 (igual que el backtest)."""
    out = x.ewm(alpha=2 / (p + 1), adjust=False).mean()
    out.iloc[: p - 1] = np.nan
    return out


def wilder_atr(df: pd.DataFrame, p: int = 14) -> pd.Series:
    h, l, c = df["high"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float)
    n = len(c)
    out = np.full(n, np.nan)
    a = 0.0
    for i in range(1, n):
        tr = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if i <= p:
            a += tr / p
            if i == p:
                out[i] = a
        else:
            a = (a * (p - 1) + tr) / p
            out[i] = a
    return pd.Series(out, index=df.index)


def wilder_rsi(c: pd.Series, p: int = 7) -> pd.Series:
    v = c.to_numpy(float)
    n = len(v)
    out = np.full(n, np.nan)
    g = l = 0.0
    for i in range(1, n):
        d = v[i] - v[i - 1]
        up, dn = max(d, 0.0), max(-d, 0.0)
        if i <= p:
            g += up / p
            l += dn / p
            if i == p:
                out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
        else:
            g = (g * (p - 1) + up) / p
            l = (l * (p - 1) + dn) / p
            out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return pd.Series(out, index=c.index)


def regime(daily_closed: pd.Series, h4_closed: pd.Series) -> int:
    """+1 / −1 / 0 con velas CERRADAS: diario vs SMA200 diaria y 4h vs EMA50 4h. 0 si falta historia."""
    if len(daily_closed) < 200 or len(h4_closed) < 50:
        return 0
    d, s200 = float(daily_closed.iloc[-1]), float(daily_closed.iloc[-200:].mean())
    e50 = float(ema(h4_closed.astype(float), 50).iloc[-1])
    h = float(h4_closed.iloc[-1])
    if d > s200 and h > e50:
        return 1
    if d < s200 and h < e50:
        return -1
    return 0


def signal(df: pd.DataFrame, trig: str, rmode: str, reg: int) -> int:
    """Señal en la ÚLTIMA vela de `df` (solo velas cerradas). Devuelve +1 / −1 / 0."""
    if len(df) < 30:
        return 0
    c = df["close"].astype(float)
    a = float(wilder_atr(df).iloc[-1])
    e20 = float(ema(c, 20).iloc[-1])
    last = float(c.iloc[-1])
    if not (a > 0) or math.isnan(e20):
        return 0
    long_ = short = False
    if trig in ("P1", "P2"):
        k = 1.0 if trig == "P1" else 2.0
        long_, short = last < e20 - k * a, last > e20 + k * a
    elif trig == "P3":
        r = float(wilder_rsi(c).iloc[-1])
        long_, short = r < 20, r > 80
    elif trig == "C1":
        prev = df.iloc[-13:-1]
        long_, short = last > float(prev["high"].max()), last < float(prev["low"].min())
    if rmode == "R1":
        if reg == 1 and long_:
            return 1
        if reg == -1 and short:
            return -1
        return 0
    return 1 if long_ else -1 if short else 0


def wick_fill(df: pd.DataFrame, d: float) -> float | None:
    """E30: precio de llenado de la compra límite a `d` bajo el cierre de 12 velas antes, en la ÚLTIMA vela cerrada.
    Se llena solo si la vela abrió en o sobre el nivel y su mínimo lo atravesó (las que abren debajo se saltean,
    igual que el backtest)."""
    if len(df) < 13:
        return None
    lv = float(df["close"].iloc[-13]) * (1 - d)
    b = df.iloc[-1]
    if float(b["low"]) < lv and float(b["open"]) >= lv:
        return lv
    return None


def new_wick_trade(strategy: dict, symbol: str, bar: pd.Series, price: float, notional: float) -> dict:
    """Operación E30 ya abierta al nivel en la vela del llenado; sin TP/SL efectivos (sale por time stop)."""
    return {
        "strategy_id": strategy["id"], "tf": strategy["tf"], "symbol": symbol, "side": 1, "status": "open",
        "signal_ts": bar["ts"], "last_bar_ts": bar["ts"], "limit_price": price, "entry_price": price,
        "entry_ts": bar["ts"], "tp": price * 1000.0, "sl": 0.0, "atr": None, "notional_usd": notional,
        "bars_waited": 0, "bars_held": 0,
    }


def regime_on(closes: pd.Series, n: int) -> bool:
    """E33: True si el ÚLTIMO cierre (vela cerrada) está por encima de la media de los últimos n cierres. Sin n velas: False."""
    if len(closes) < n:
        return False
    c = closes.astype(float)
    return float(c.iloc[-1]) > float(c.iloc[-n:].mean())


def new_regime_trade(strategy: dict, symbol: str, bar: pd.Series, notional: float) -> dict:
    """Operación E33 abierta al cierre de la vela de señal; sin TP/SL efectivos (sale por régimen)."""
    px = float(bar["close"])
    return {
        "strategy_id": strategy["id"], "tf": strategy["tf"], "symbol": symbol, "side": 1, "status": "open",
        "signal_ts": bar["ts"], "last_bar_ts": bar["ts"], "limit_price": px, "entry_price": px,
        "entry_ts": bar["ts"], "tp": px * 1000.0, "sl": 0.0, "atr": None, "notional_usd": notional,
        "bars_waited": 0, "bars_held": 0,
    }


def advance_regime(t: dict, df: pd.DataFrame, n: int) -> dict:
    """Avanza una operación E33 con el historial de velas CERRADAS `df` (incluye las anteriores para la SMA). Recorre
    las velas posteriores a t['last_bar_ts'] en orden; cierra al cierre de la primera cuyo cierre no supera la SMA(n)
    calculada hasta esa vela inclusive. Con menos de n velas de historia no sale (no hay régimen medible). Puro."""
    t = dict(t)
    c = df["close"].astype(float).reset_index(drop=True)
    last = pd.Timestamp(t["last_bar_ts"])
    for j in range(len(df)):
        ts = df["ts"].iloc[j]
        if pd.Timestamp(ts) <= last:
            continue
        t["last_bar_ts"] = ts
        t["bars_held"] = int(t.get("bars_held") or 0) + 1
        if j + 1 >= n and not regime_on(c.iloc[: j + 1], n):
            return _close(t, float(c.iloc[j]), "regime", ts)
    return t


# ------------------------------------------------------------------ ciclo de vida (puro)

def exit_cost(kind: str) -> float:
    """Costo total ida y vuelta (fracción del nocional) según cómo salió."""
    if kind == "regime":
        return 2 * (SPOT_TAKER + SPOT_SLIP)
    return MAKER + (MAKER if kind == "tp" else TAKER + SLIP) + FUND


def advance(t: dict, bars: pd.DataFrame) -> dict:
    """Avanza una operación con velas CERRADAS posteriores a t['last_bar_ts'] (en orden). Puro: devuelve una copia.

    Estados: pending → open → closed | cancelled. Campos usados: side (+1/−1), limit_price, tp, sl, bars_waited,
    bars_held. Al cerrar completa exit_price, exit_reason ('tp'|'sl'|'time'), gross_ret, cost_ret, net_ret."""
    t = dict(t)
    d = int(t["side"])
    for _, b in bars.iterrows():
        hi, lo, cl = float(b["high"]), float(b["low"]), float(b["close"])
        t["last_bar_ts"] = b["ts"]
        if t["status"] == "pending":
            t["bars_waited"] = int(t.get("bars_waited") or 0) + 1
            lim = float(t["limit_price"])
            if (lo < lim) if d == 1 else (hi > lim):
                t["status"] = "open"
                t["entry_price"] = lim
                t["entry_ts"] = b["ts"]
                t["bars_held"] = 0
                if (lo <= float(t["sl"])) if d == 1 else (hi >= float(t["sl"])):   # vela del llenado: solo SL
                    return _close(t, float(t["sl"]), "sl", b["ts"])
            elif t["bars_waited"] >= FILL_BARS:
                t["status"] = "cancelled"
                return t
            continue
        if t["status"] == "open":
            t["bars_held"] = int(t.get("bars_held") or 0) + 1
            sl, tp = float(t["sl"]), float(t["tp"])
            if (lo <= sl) if d == 1 else (hi >= sl):
                return _close(t, sl, "sl", b["ts"])
            if (hi > tp) if d == 1 else (lo < tp):
                return _close(t, tp, "tp", b["ts"])
            if t["bars_held"] >= TIME_STOP_BARS:
                return _close(t, cl, "time", b["ts"])
    return t


def _close(t: dict, price: float, kind: str, ts) -> dict:
    d, entry = int(t["side"]), float(t["entry_price"])
    gross = d * (price - entry) / entry
    cost = exit_cost(kind)
    t.update(status="closed", exit_price=price, exit_reason=kind, exit_ts=ts,
             gross_ret=gross, cost_ret=cost, net_ret=gross - cost)
    return t


def settle(net_ret: float, notional: float, savings_pct: float) -> tuple[float, float]:
    """P&L en USD y parte que va al balde savings del sandbox (solo ganancias netas)."""
    pnl = net_ret * notional
    return pnl, (pnl * savings_pct if pnl > 0 else 0.0)


@dataclass
class BookState:
    trading_equity: float
    savings: float
    day_start_equity: float
    day_pnl: float
    open_count: int


def book_state(capital: float, daily: list[dict], open_count: int, now: datetime) -> BookState:
    """daily: filas {day (fecha UTC), pnl_usd, savings_usd} de un libro (vista v_sandbox_daily + cierres del ciclo).
    Capital de trading = inicial + P&L cerrado − savings. P&L del día = filas del día UTC de `now`."""
    today = now.astimezone(timezone.utc).date()
    pnl_all = sum(float(r.get("pnl_usd") or 0) for r in daily)
    sav = sum(float(r.get("savings_usd") or 0) for r in daily)
    td = [r for r in daily if pd.Timestamp(r["day"]).date() == today]
    pnl_today = sum(float(r.get("pnl_usd") or 0) for r in td)
    sav_today = sum(float(r.get("savings_usd") or 0) for r in td)
    eq = capital + pnl_all - sav
    return BookState(trading_equity=eq, savings=sav, day_start_equity=eq - (pnl_today - sav_today),
                     day_pnl=pnl_today, open_count=open_count)


def entries_allowed(st: BookState, cfg: dict) -> tuple[bool, str]:
    base = st.day_start_equity
    if base <= 0:
        return False, "sin_capital"
    if st.day_pnl <= -cfg["daily_loss_limit_pct"] * base:
        return False, "limite_perdida_diaria"
    if st.day_pnl >= cfg["daily_profit_lock_pct"] * base:
        return False, "ganancia_del_dia_asegurada"
    if st.open_count >= int(cfg["max_open"]):
        return False, "max_abiertas"
    return True, ""


def new_trade(strategy: dict, symbol: str, side: int, bar: pd.Series, atr: float, notional: float) -> dict:
    lim = float(bar["close"])
    return {
        "strategy_id": strategy["id"], "tf": strategy["tf"], "symbol": symbol, "side": side, "status": "pending",
        "signal_ts": bar["ts"], "last_bar_ts": bar["ts"], "limit_price": lim,
        "tp": lim + side * float(strategy["a"]) * atr, "sl": lim - side * float(strategy["b"]) * atr,
        "atr": atr, "notional_usd": notional, "bars_waited": 0, "bars_held": 0,
    }


# ------------------------------------------------------------------ I/O

def _df(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close"])
    df = pd.DataFrame(rows)[["ts", "open", "high", "low", "close"]]
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c])
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def closed(df: pd.DataFrame, minutes: int, now: datetime) -> pd.DataFrame:
    if df.empty:
        return df
    return df[df["ts"] + pd.Timedelta(minutes=minutes) <= pd.Timestamp(now)].reset_index(drop=True)


MAX_CATCHUP_BARS = 3   # velas cerradas entre ciclos que se recuperan como máximo (motor caído: no se rellena más)
_STATE: dict = {}       # en memoria del proceso: hora del ciclo anterior (al reiniciar, solo la última vela)


def candidate_bars(df: pd.DataFrame, minutes: int, prev_run: datetime | None, now: datetime) -> list[int]:
    """Índices (de la más vieja a la más nueva) de las velas cerradas a evaluar en este ciclo: siempre la última, más
    las que cerraron después del ciclo anterior (si dos ciclos quedan a más de una vela de distancia, la del medio no se
    pierde). Cada vela se evalúa una sola vez, en el primer ciclo después de su cierre; tope MAX_CATCHUP_BARS."""
    n = len(df)
    if n == 0:
        return []
    out = [n - 1]
    if prev_run is not None and prev_run < now:
        cut = pd.Timestamp(prev_run)
        j = n - 2
        while j >= 0 and len(out) < MAX_CATCHUP_BARS:
            if pd.Timestamp(df["ts"].iloc[j]) + pd.Timedelta(minutes=minutes) > cut:
                out.append(j)
                j -= 1
            else:
                break
    return sorted(out)


_JSON_TS = ("signal_ts", "last_bar_ts", "entry_ts", "exit_ts")


def _row(t: dict) -> dict:
    out = {}
    for k, v in t.items():
        if k in _JSON_TS and v is not None:
            out[k] = pd.Timestamp(v).isoformat()
        elif isinstance(v, (np.floating,)):
            out[k] = float(v)
        elif isinstance(v, (np.integer,)):
            out[k] = int(v)
        else:
            out[k] = v
    return out


async def run(db, md, raw_cfg: dict | None, now: datetime | None = None) -> dict:
    """Un ciclo: avanza abiertas/pendientes y abre nuevas. Devuelve un resumen."""
    cfg = {**DEFAULTS, **(raw_cfg or {})}
    if not cfg.get("enabled"):
        return {"skipped": "disabled"}
    now = now or datetime.now(timezone.utc)
    live = await db.select(TABLE, filters={"status": "pending"}) + await db.select(TABLE, filters={"status": "open"})
    # Libros que avanza otro módulo (p. ej. ai_discretionary, src/sandbox/discretionary.py): este ciclo no los toca.
    live = [t for t in live if t.get("strategy_id") not in EXTERNAL_BOOKS]
    daily = await db.select(DAILY_VIEW, columns=["day", "strategy_id", "pnl_usd", "savings_usd"])
    last_end = {(r["strategy_id"], r["symbol"]): pd.Timestamp(r["last_bar_ts"])
                for r in await db.select(LAST_END_VIEW) if r.get("last_bar_ts")}
    candles: dict[tuple[str, str], pd.DataFrame] = {}

    async def bars(sym: str, tf: str, limit: int) -> pd.DataFrame:
        key = (sym, tf)
        if key not in candles:
            minutes = {"5m": 5, "1h": 60, "4h": 240, "1d": 1440}[tf]
            candles[key] = closed(_df(await md.fetch_ohlcv(sym, tf, limit=limit)), minutes, now)
        return candles[key]

    prev_run = _STATE.get("last_run")
    _STATE["last_run"] = now
    summary: dict = {"advanced": 0, "closed": 0, "opened": 0, "books": {}}
    busy: set[tuple[str, str]] = set()          # (estrategia, símbolo) que no abren en este ciclo
    still_live: set[tuple[str, str]] = set()    # pendientes/abiertas tras avanzar (cuentan para max_open)
    strat_by_id = {s.get("id"): s for s in cfg["strategies"]}
    for t in live:
        df = await bars(t["symbol"], t["tf"], 300)
        after = df[df["ts"] > pd.Timestamp(t["last_bar_ts"])]
        if after.empty:
            busy.add((t["strategy_id"], t["symbol"]))
            still_live.add((t["strategy_id"], t["symbol"]))
            continue
        st_cfg = strat_by_id.get(t["strategy_id"]) or {}
        if st_cfg.get("trig") == "SMA" or (not st_cfg and t["tf"] == "1d"):
            nt = advance_regime(t, df, int(st_cfg.get("n", REGIME_SMA_DEFAULT)))
        else:
            nt = advance(t, after)
        if nt["status"] == "closed":
            pnl, sav = settle(float(nt["net_ret"]), float(nt["notional_usd"]), float(cfg["savings_pct"]))
            nt.update(pnl_usd=pnl, savings_usd=sav)
            daily.append({"strategy_id": t["strategy_id"], "pnl_usd": pnl, "savings_usd": sav,
                          "day": pd.Timestamp(nt["exit_ts"]).tz_convert("UTC").date().isoformat()})
            summary["closed"] += 1
        # También si cerró o se canceló en este ciclo: la próxima señal se evalúa desde la vela siguiente
        # (igual que el backtest: i = salida + 1; cancelada: señal + 4).
        busy.add((t["strategy_id"], t["symbol"]))
        if nt["status"] in ("pending", "open"):
            still_live.add((t["strategy_id"], t["symbol"]))
        else:
            last_end[(t["strategy_id"], t["symbol"])] = pd.Timestamp(nt["last_bar_ts"])
        upd = {k: v for k, v in _row(nt).items() if k != "id"}
        await db.update(TABLE, upd, {"id": t["id"]})
        summary["advanced"] += 1

    for strat in cfg["strategies"]:
        sid = strat["id"]
        scfg = {**cfg, **{k: strat[k] for k in ("capital_usd", "notional_pct", "max_open", "daily_loss_limit_pct",
                                                  "daily_profit_lock_pct") if k in strat}}
        st = book_state(float(scfg["capital_usd"]), [r for r in daily if r.get("strategy_id") == sid],
                        sum(1 for b in still_live if b[0] == sid), now)
        info = {"equity": round(st.trading_equity, 4), "savings": round(st.savings, 4),
                "day_pnl": round(st.day_pnl, 4), "blocked": ""}
        summary["books"][sid] = info
        for sym in strat.get("universe", []):
            if (sid, sym) in busy:
                continue
            ok, why = entries_allowed(st, scfg)
            if not ok:
                info["blocked"] = why
                break
            df = await bars(sym, strat["tf"], 300)
            if len(df) < 60:
                continue
            # Nunca señal en (o antes de) la última vela de una operación terminada: el backtest sigue en salida + 1
            # (cancelada: señal + 4). En 1h la misma vela sigue siendo la última cerrada durante 12 ciclos de 5 min.
            prev_end = last_end.get((sid, sym))
            minutes = TF_MINUTES.get(strat["tf"], 5)
            nt = None
            for j in candidate_bars(df, minutes, prev_run, now):
                bar_ts = pd.Timestamp(df["ts"].iloc[j])
                if prev_end is not None and bar_ts <= prev_end:
                    continue
                sub = df.iloc[: j + 1]
                notional = round(float(scfg["notional_pct"]) * st.trading_equity, 4)
                if strat["trig"] == "SMA":
                    if not regime_on(sub["close"], int(strat.get("n", REGIME_SMA_DEFAULT))):
                        continue
                    nt = new_regime_trade(strat, sym, sub.iloc[-1], notional)
                    nt["regime"] = 1
                elif strat["trig"] == "W1":
                    px = wick_fill(sub, float(strat.get("d", 0.05)))
                    if px is None:
                        continue
                    nt = new_wick_trade(strat, sym, sub.iloc[-1], px, notional)
                    nt["regime"] = 0
                else:
                    reg = 0
                    if strat["rmode"] == "R1":
                        # Régimen con las velas 1d/4h ya cerradas AL CIERRE de la vela evaluada (causal).
                        at = (bar_ts + pd.Timedelta(minutes=minutes)).to_pydatetime()
                        d1 = closed(await bars(sym, "1d", 260), 1440, at)
                        h4 = closed(await bars(sym, "4h", 120), 240, at)
                        reg = regime(d1["close"], h4["close"])
                    side = signal(sub, strat["trig"], strat["rmode"], reg)
                    if not side:
                        continue
                    atr = float(wilder_atr(sub).iloc[-1])
                    nt = new_trade(strat, sym, side, sub.iloc[-1], atr, notional)
                    nt["regime"] = reg
                break
            if nt is None:
                continue
            try:
                await db.insert(TABLE, _row(nt))
            except Exception as e:   # unicidad (strategy_id, symbol, signal_ts): ya registrada
                log.info("sandbox_insert_skip", symbol=sym, error=str(e)[:120])
                continue
            busy.add((sid, sym))
            st.open_count += 1
            summary["opened"] += 1
    return summary

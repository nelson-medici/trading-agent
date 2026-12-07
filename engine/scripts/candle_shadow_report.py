"""
Informe del shadow E12 (patrones de velas 5m/15m). Preregistro: engine/docs/prereg-e12-velas-shadow-20261207.md.

Lee las señales de `candle_shadow_signals` (paginado; o un JSON exportado con --signals), deduplica por
(símbolo, marco, patrón, apertura de t), baja velas públicas de Binance
del período (sin key), resuelve cada señal de forma determinística, construye la base (todas las velas del mismo
símbolo × marco × período como señal long y short), calcula las métricas preregistradas por patrón × marco
(20 pruebas, Benjamini-Hochberg q=0,05), el estrato secundario b/entrada >= 0,30 % y el sandbox de USD 100.
Antes de 2027-01-07 00:00 UTC el informe es descriptivo; no cambia reglas.

Uso, desde engine/:
  python scripts/candle_shadow_report.py [--signals rows.json] [--start ISO] [--end ISO] [--out data/e12_report.json]
Las funciones de cálculo son puras (sin I/O); el I/O está en fetch_candles / load_signals_db / main.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.research.candle_shadow import (  # noqa: E402
    COST_MAKER, COST_TAKER, HORIZON, MIN_PRIOR_BARS, PATTERNS, START_FILE, SYMBOLS, TABLE,
    TF_MINUTES, TIMEFRAMES, atr_wilder, resolve_arrays,
)

BOOT_B = 10_000
BOOT_SEED = 12
BH_Q = 0.05
MIN_N = 200
MIN_DAYS = 10
STRATUM_B = 0.0030          # estrato secundario: b/entrada >= 0,30 %
SANDBOX_CAPITAL = 100.0
SANDBOX_NOMINAL = 10.0
EVAL_DATE = "2027-01-07T00:00:00+00:00"


def _td(tf: str) -> pd.Timedelta:
    return pd.Timedelta(minutes=TF_MINUTES[tf])


# ------------------------------------------------------------------ señales

def parse_signals(rows: list[dict]) -> list[dict]:
    """Filas de candle_shadow_signals -> señales normalizadas (descarta lo incompleto o desconocido)."""
    out = []
    for r in rows:
        pattern, tf = r.get("pattern") or "", r.get("tf")
        if pattern not in PATTERNS or tf not in TF_MINUTES or not r.get("bar_open_time") or r.get("atr") is None \
                or not r.get("symbol"):
            continue
        reg = r.get("registered_at")
        out.append({
            "symbol": r["symbol"], "tf": tf, "pattern": pattern,
            "direction": 1 if int(r.get("direction") or 0) > 0 else -1,
            "atr": float(r["atr"]), "late": bool(r.get("late")),
            "bar_open_time": pd.Timestamp(r["bar_open_time"]).tz_convert("UTC"),
            "registered_at": pd.Timestamp(reg).tz_convert("UTC") if reg else None,
        })
    return sorted(out, key=lambda s: (s["bar_open_time"], s["symbol"], s["tf"], s["pattern"]))


def dedup_signals(signals: list[dict]) -> tuple[list[dict], int]:
    """Una señal = (símbolo, marco, patrón, apertura de t). Conserva la primera registrada y cuenta los duplicados."""
    best: dict[tuple, dict] = {}
    n = 0
    for s in signals:
        key = (s["symbol"], s["tf"], s["pattern"], s["bar_open_time"])
        cur = best.get(key)
        if cur is None:
            best[key] = s
            continue
        n += 1
        a, b = s.get("registered_at"), cur.get("registered_at")
        if a is not None and (b is None or a < b):
            best[key] = s
    out = sorted(best.values(), key=lambda s: (s["bar_open_time"], s["symbol"], s["tf"], s["pattern"]))
    return out, n


def resolve_signal(sig: dict, df: pd.DataFrame, H: int = HORIZON) -> dict:
    """Entrada = apertura de t+1; b = ATR[t] registrado; ver candle_shadow.resolve."""
    tf = sig["tf"]
    t = sig["bar_open_time"]
    entry_time = t + _td(tf)
    res = {"entry_time": entry_time, "entry": None, "outcome": None, "gross_ret": None, "bars": 0,
           "exit_time": None, "bpct": None}
    if df is None or entry_time not in df.index:
        return res
    i = df.index.get_loc(entry_time)
    fut = df.iloc[i: i + H]
    entry = float(fut["open"].iloc[0])
    if len(fut) < H:                       # sin sus H velas cerradas: pendiente (aunque ya haya tocado una barrera)
        res.update(entry=entry, bars=len(fut), bpct=sig["atr"] / entry)
        return res
    r = resolve_arrays(entry, sig["direction"], sig["atr"], fut["high"].to_numpy(float).tolist(),
                       fut["low"].to_numpy(float).tolist(), fut["close"].to_numpy(float).tolist(), H)
    res.update(entry=entry, outcome=r["outcome"], gross_ret=r["gross_ret"], bars=r["bars"],
               bpct=sig["atr"] / entry)
    if r["outcome"] is not None:
        res["exit_time"] = entry_time + r["bars"] * _td(tf)
    return res


# ------------------------------------------------------------------ base

def build_base(df: pd.DataFrame, tf: str, start_bar: pd.Timestamp, end: pd.Timestamp, H: int = HORIZON) -> dict:
    """Todas las velas t (con >= 30 previas, apertura en [start_bar, end - duración]) como señal long y short.
    Devuelve arrays por vela resuelta: bpct, hit/gross de long (l) y short (s)."""
    atr = atr_wilder(df).to_numpy(float)
    o = df["open"].to_numpy(float).tolist()
    hi = df["high"].to_numpy(float).tolist()
    lo = df["low"].to_numpy(float).tolist()
    cl = df["close"].to_numpy(float).tolist()
    idx = df.index
    bpct, hit_l, hit_s, g_l, g_s, ts = [], [], [], [], [], []
    for i in range(MIN_PRIOR_BARS, len(df) - H):   # exige las H velas cerradas posteriores a t
        t = idx[i]
        if t < start_bar or t + _td(tf) > end or not math.isfinite(atr[i]) or atr[i] <= 0:
            continue
        e = o[i + 1]
        rl = resolve_arrays(e, 1, atr[i], hi[i + 1: i + 1 + H], lo[i + 1: i + 1 + H], cl[i + 1: i + 1 + H], H)
        rs = resolve_arrays(e, -1, atr[i], hi[i + 1: i + 1 + H], lo[i + 1: i + 1 + H], cl[i + 1: i + 1 + H], H)
        if rl["outcome"] is None or rs["outcome"] is None:
            continue
        bpct.append(atr[i] / e)
        ts.append(t.value)
        hit_l.append(rl["outcome"] == 1)
        hit_s.append(rs["outcome"] == 1)
        g_l.append(rl["gross_ret"])
        g_s.append(rs["gross_ret"])
    return {"n": len(bpct), "bpct": np.array(bpct), "t": np.array(ts, dtype="int64"), "hit": {1: np.array(hit_l, float), -1: np.array(hit_s, float)},
            "gross": {1: np.array(g_l), -1: np.array(g_s)}}


def base_p0(base: dict, d: int, stratum: bool = False, half: str | None = None,
            mid: pd.Timestamp | None = None) -> dict | None:
    """p0 (tasa de objetivo) y EV0 neto (taker/maker) de la base en la dirección d; opcionalmente solo estrato
    y/o solo una mitad temporal ("first": t < mid, "second": t >= mid), con la base de ESA mitad."""
    if not base or base["n"] == 0:
        return None
    m = base["bpct"] >= STRATUM_B if stratum else np.ones(base["n"], bool)
    if half is not None:
        m = m & ((base["t"] < mid.value) if half == "first" else (base["t"] >= mid.value))
    if not m.any():
        return None
    g = base["gross"][d][m]
    return {"n": int(m.sum()), "p0": float(base["hit"][d][m].mean()),
            "ev0_taker": float((g - COST_TAKER).mean()), "ev0_maker": float((g - COST_MAKER).mean())}


# ------------------------------------------------------------------ estadística

def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (c - h, c + h)


def benjamini_hochberg(pvals: list[float], q: float = BH_Q) -> list[bool]:
    """BH step-up: rechaza todas las pruebas con p <= p_(k), k = mayor i con p_(i) <= i/m * q."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    kmax = 0
    for rank, i in enumerate(order, start=1):
        if pvals[i] <= rank / m * q:
            kmax = rank
    rej = [False] * m
    for rank, i in enumerate(order, start=1):
        if rank <= kmax:
            rej[i] = True
    return rej


def _day_groups(days: np.ndarray, *vals: np.ndarray) -> tuple[np.ndarray, ...]:
    """Suma por día distinto (orden estable) de cada vector, más el conteo por día."""
    uniq, inv = np.unique(days, return_inverse=True)
    sums = [np.bincount(inv, weights=v, minlength=len(uniq)) for v in vals]
    cnt = np.bincount(inv, minlength=len(uniq)).astype(float)
    return (*sums, cnt)


def boot_delta_p(days: np.ndarray, diff: np.ndarray, B: int = BOOT_B, seed: int = BOOT_SEED) -> float:
    """p unilateral (Δ > 0) por bootstrap de bloques por día: p = (1 + #{Δ* <= 0}) / (B + 1)."""
    if len(diff) == 0:
        return 1.0
    s, c = _day_groups(days, diff)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(s), size=(B, len(s)))
    d_star = s[idx].sum(axis=1) / c[idx].sum(axis=1)
    return float((1 + np.sum(d_star <= 0)) / (B + 1))


def boot_mean_ci(days: np.ndarray, x: np.ndarray, B: int = BOOT_B, seed: int = BOOT_SEED) -> tuple[float, float]:
    """IC 95 % (percentiles 2,5 / 97,5) de la media de x con remuestreo de días."""
    if len(x) == 0:
        return (float("nan"), float("nan"))
    s, c = _day_groups(days, x)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(s), size=(B, len(s)))
    m = s[idx].sum(axis=1) / c[idx].sum(axis=1)
    return (float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5)))


# ------------------------------------------------------------------ métricas

def _profit_factor(net: np.ndarray) -> float | None:
    pos, neg = net[net > 0].sum(), -net[net < 0].sum()
    if neg == 0:
        return None if pos == 0 else float("inf")
    return float(pos / neg)


def group_metrics(recs: list[dict], n_candles: int, mid: pd.Timestamp, with_boot: bool = True,
                  key: str = "p0") -> dict:
    """Métricas de un grupo de señales resueltas y no tardías. `recs` lleva p0/ev0 de la base de su símbolo."""
    n = len(recs)
    if n == 0:
        return {"n": 0, "days": 0}
    hit = np.array([r["outcome"] == 1 for r in recs], float)
    p0 = np.array([r[key] for r in recs], float)
    g = np.array([r["gross_ret"] for r in recs], float)
    net_t, net_m = g - COST_TAKER, g - COST_MAKER
    days = np.array([r["day"] for r in recs])
    k = int(hit.sum())
    lo, hi = wilson(k, n)
    m = {
        "n": n, "days": int(len(set(days.tolist()))), "coverage": (n / n_candles if n_candles else None),
        "precision": k / n, "wilson_lo": lo, "wilson_hi": hi,
        "p0": float(p0.mean()), "delta": float(hit.mean() - p0.mean()),
        "ev_taker": float(net_t.mean()), "ev_maker": float(net_m.mean()),
        "ev0_taker": float(np.mean([r["ev0_taker" if key == "p0" else "ev0_taker_s"] for r in recs])),
        "profit_factor": _profit_factor(net_t),
        "expired_rate": float(np.mean([r["outcome"] == 0 for r in recs])),
    }
    if with_boot:
        m["p_value"] = boot_delta_p(days, hit - p0)
        m["ev_taker_ci95"] = list(boot_mean_ci(days, net_t))
    hk = key + "_half"                           # p0 de la base de la MISMA mitad (enmienda v1.1 punto 1)
    first = [r for r in recs if r["bar_open_time"] < mid and not math.isnan(r.get(hk, float("nan")))]
    second = [r for r in recs if r["bar_open_time"] >= mid and not math.isnan(r.get(hk, float("nan")))]
    m["halves"] = {}
    for lab, part in (("first", first), ("second", second)):
        if part:
            h = np.array([r["outcome"] == 1 for r in part], float)
            q = np.array([r[hk] for r in part], float)
            m["halves"][lab] = {"n": len(part), "delta": float(h.mean() - q.mean()),
                                "precision": float(h.mean())}
        else:
            m["halves"][lab] = {"n": 0, "delta": None, "precision": None}
    dh = [m["halves"][x]["delta"] for x in ("first", "second")]
    m["delta_same_sign_halves"] = bool(all(v is not None and v > 0 for v in dh))
    bysym = {}
    for sym in sorted({r["symbol"] for r in recs}):
        part = [r for r in recs if r["symbol"] == sym]
        h = np.array([r["outcome"] == 1 for r in part], float)
        q = np.array([r[key] for r in part], float)
        gg = np.array([r["gross_ret"] for r in part], float)
        bysym[sym] = {"n": len(part), "precision": float(h.mean()), "p0": float(q.mean()),
                      "delta": float(h.mean() - q.mean()), "ev_taker": float((gg - COST_TAKER).mean())}
    m["by_symbol"] = bysym
    return m


def classify(m: dict, survives_bh: bool) -> str:
    if m.get("n", 0) < MIN_N:
        return "no concluyente"
    informative = (m["n"] >= MIN_N and m["days"] >= MIN_DAYS and survives_bh and m["delta_same_sign_halves"])
    if not informative:
        return "no informativo"
    if m["ev_taker"] > 0 and m["ev_taker_ci95"][0] > 0:
        return "aprovechable"
    return "informativo"


# ------------------------------------------------------------------ sandbox

def sandbox(recs: list[dict], capital: float = SANDBOX_CAPITAL, nominal: float = SANDBOX_NOMINAL,
            cost: float = COST_TAKER) -> dict:
    """Replay determinístico: cada señal no tardía abre una operación de nocional min(nominal, equity realizado) con
    costo taker; máximo una abierta por símbolo × marco (las demás no operan). Sin control de margen: la exposición
    simultánea puede superar el capital y se informa la máxima (nocional y nº de posiciones). Una operación aún sin
    resolver sigue abierta y bloquea su símbolo × marco; si `unresolvable` (sin velas 2·H después de t) se informa
    aparte, no genera resultado y libera su símbolo × marco en t + 2·H."""
    sigs = sorted((r for r in recs if not r["late"]),
                  key=lambda r: (r["entry_time"], r["symbol"], r["tf"], r["pattern"]))
    equity = capital
    peak = capital
    max_dd = 0.0
    open_until: dict[tuple, float] = {}
    heap: list = []
    active: list[tuple[float, float]] = []            # (instante de salida, nocional) de posiciones vivas
    max_exposure = 0.0
    max_concurrent = 0
    seq = 0
    n_trades = n_skipped = n_open = wins = n_no_equity = n_unres = 0

    def realize(upto: float) -> None:
        nonlocal equity, peak, max_dd, wins
        while heap and heap[0][0] <= upto:
            _, _, pnl = heapq.heappop(heap)
            equity += pnl
            wins += pnl > 0
            peak = max(peak, equity)
            max_dd = max(max_dd, (peak - equity) / peak if peak > 0 else 0.0)

    for r in sigs:
        et = r["entry_time"].timestamp()
        realize(et)
        key = (r["symbol"], r["tf"])
        if open_until.get(key, -math.inf) > et:
            n_skipped += 1
            continue
        notional = min(nominal, equity)
        if notional <= 0:
            n_no_equity += 1
            continue
        if r["outcome"] is None:
            if r.get("unresolvable"):
                n_unres += 1
                xt = (r["entry_time"] - _td(r["tf"]) + 2 * HORIZON * _td(r["tf"])).timestamp()
                open_until[key] = xt
            else:
                n_trades += 1
                n_open += 1
                xt = math.inf
                open_until[key] = math.inf
        else:
            n_trades += 1
            xt = r["exit_time"].timestamp()
            open_until[key] = xt
            seq += 1
            heapq.heappush(heap, (xt, seq, notional * (r["gross_ret"] - cost)))
        active = [(x, n) for x, n in active if x > et]
        active.append((xt, notional))
        max_exposure = max(max_exposure, sum(n for _, n in active))
        max_concurrent = max(max_concurrent, len(active))
    realize(math.inf)
    closed = n_trades - n_open
    return {"capital": capital, "nominal": nominal, "trades": n_trades, "closed": closed, "open": n_open,
            "skipped_open_same_key": n_skipped, "skipped_no_equity": n_no_equity, "unresolvable": n_unres,
            "max_exposure_notional": max_exposure, "max_concurrent_positions": max_concurrent,
            "wins": int(wins), "win_rate": (wins / closed if closed else None),
            "final_equity": equity, "return_pct": ((equity / capital - 1) * 100 if capital else 0.0), "max_dd_pct": max_dd * 100}


# ------------------------------------------------------------------ informe completo (puro)

def closed_candles(df: pd.DataFrame | None, tf: str, eff_end: pd.Timestamp) -> pd.DataFrame | None:
    """Solo velas cerradas a `eff_end` (= floor(ahora al marco)): descarta la vela en curso (open + duración > fin)."""
    if df is None or len(df) == 0:
        return df
    return df[df.index + _td(tf) <= eff_end]


def build_report(signals: list[dict], candles: dict, start: pd.Timestamp, end: pd.Timestamp,
                 now: pd.Timestamp | None = None) -> dict:
    """signals: parse_signals; candles: {(símbolo, tf): DataFrame open/high/low/close/volume con índice UTC}.
    `now` (por defecto = end) acota el fin efectivo: fin = min(end, now); fin por marco = floor(fin al marco)."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if now is not None:
        end = min(end, pd.Timestamp(now))
    mid = start + (end - start) / 2
    eff = {tf: end.floor(f"{TF_MINUTES[tf]}min") for tf in TIMEFRAMES}
    signals, n_dups = dedup_signals(signals)
    candles = {k: closed_candles(df, k[1], eff[k[1]]) for k, df in candles.items()}
    bases, n_candles = {}, {tf: 0 for tf in TIMEFRAMES}
    for (sym, tf), df in candles.items():
        if df is None or len(df) == 0:
            continue
        sb = start.floor(f"{TF_MINUTES[tf]}min") - _td(tf)
        b = build_base(df, tf, sb, eff[tf])
        bases[(sym, tf)] = b
        n_candles[tf] += b["n"]

    recs, pending, unres = [], 0, 0
    for s in signals:
        e = eff[s["tf"]]
        if s["bar_open_time"] + _td(s["tf"]) > e:        # su vela t aún no está cerrada
            continue
        r = {**s, **resolve_signal(s, candles.get((s["symbol"], s["tf"])))}
        r["day"] = s["bar_open_time"].date().isoformat()
        r["unresolvable"] = r["outcome"] is None and s["bar_open_time"] + 2 * HORIZON * _td(s["tf"]) <= e
        if r["outcome"] is None:
            pending += 1
            unres += r["unresolvable"]
        recs.append(r)
    for r in recs:
        b = bases.get((r["symbol"], r["tf"]))
        half = "first" if r["bar_open_time"] < mid else "second"
        for stratum, sfx in ((False, ""), (True, "_s")):
            bp = base_p0(b, r["direction"], stratum)
            r["p0" + sfx] = bp["p0"] if bp else float("nan")
            r["ev0_taker" + sfx] = bp["ev0_taker"] if bp else float("nan")
            r["ev0_maker" + sfx] = bp["ev0_maker"] if bp else float("nan")
            bh = base_p0(b, r["direction"], stratum, half, mid)
            r["p0" + sfx + "_half"] = bh["p0"] if bh else float("nan")
    # Principal: no tardías y resueltas, con base disponible.
    main = [r for r in recs if not r["late"] and r["outcome"] is not None and not math.isnan(r["p0"])]
    results = []
    for tf in TIMEFRAMES:
        for pat in PATTERNS:
            grp = [r for r in main if r["tf"] == tf and r["pattern"] == pat]
            m = group_metrics(grp, n_candles[tf], mid)
            strat = [r for r in grp if r["bpct"] >= STRATUM_B and not math.isnan(r["p0_s"])]
            m_s = group_metrics(strat, n_candles[tf], mid, with_boot=False, key="p0_s")
            m_s.pop("by_symbol", None)
            results.append({"pattern": pat, "tf": tf, "metrics": m, "stratum_b030": m_s,
                            "p_value": m.get("p_value", 1.0)})
    rej = benjamini_hochberg([x["p_value"] for x in results], BH_Q)
    for x, ok in zip(results, rej):
        x["survives_bh"] = bool(ok)
        x["status"] = classify(x["metrics"], bool(ok))
    sbx = sandbox(recs)
    return {
        "start": str(start), "end": str(end), "effective_end": {k: str(v) for k, v in eff.items()},
        "midpoint": str(mid), "eval_date": EVAL_DATE,
        "signals_total": len(recs), "signals_late": sum(r["late"] for r in recs),
        "signals_pending": pending, "signals_unresolvable": int(unres), "duplicates_dropped": n_dups,
        "base_candles": n_candles, "tests": len(results),
        "bh_q": BH_Q, "results": results, "sandbox": sbx,
    }


def format_table(rep: dict) -> str:
    def f(v, fmt):
        return "-" if v is None or (isinstance(v, float) and math.isnan(v)) else format(v, fmt)
    lines = [f"E12 velas shadow  {rep['start'][:16]} -> {rep['end'][:16]}  señales={rep['signals_total']} "
             f"tardías={rep['signals_late']} pendientes={rep['signals_pending']} "
             f"no resolubles={rep['signals_unresolvable']} duplicados descartados={rep['duplicates_dropped']}",
             f"{'patrón':15s} {'tf':3s} {'n':>5s} {'días':>4s} {'prec':>6s} {'Wilson':>13s} {'p0':>6s} {'Δ':>7s} "
             f"{'EVtak':>8s} {'EVmak':>8s} {'PF':>5s} {'venc':>5s} {'p':>7s} BH  estado"]
    for x in rep["results"]:
        m = x["metrics"]
        if not m.get("n"):
            lines.append(f"{x['pattern']:15s} {x['tf']:3s} {0:5d}")
            continue
        w = f"{m['wilson_lo']:.2f}-{m['wilson_hi']:.2f}"
        lines.append(f"{x['pattern']:15s} {x['tf']:3s} {m['n']:5d} {m['days']:4d} {m['precision']:6.1%} {w:>13s} "
                     f"{m['p0']:6.1%} {m['delta']:+7.1%} {m['ev_taker']:+8.3%} {m['ev_maker']:+8.3%} "
                     f"{f(m['profit_factor'], '.2f'):>5s} {m['expired_rate']:5.0%} {m['p_value']:7.4f} "
                     f"{'si' if x['survives_bh'] else 'no':3s} {x['status']}")
    s = rep["sandbox"]
    lines.append(f"Sandbox USD {s['capital']:.0f}: operaciones={s['trades']} (abiertas {s['open']}, omitidas por "
                 f"posición abierta {s['skipped_open_same_key']}) equity={s['final_equity']:.2f} "
                 f"({s['return_pct']:+.1f}%) caída máx {s['max_dd_pct']:.1f}% win {f(s['win_rate'], '.0%')} | "
                 f"no resolubles {s['unresolvable']} | exposición máx simultánea USD {s['max_exposure_notional']:.0f} "
                 f"({s['max_concurrent_positions']} posiciones)")
    return "\n".join(lines)


# ------------------------------------------------------------------ I/O

def load_signals_db(start_iso: str) -> list[dict]:
    """Lee candle_shadow_signals paginado (orden estable registered_at, id)."""
    from src.core.db import get_db
    db = get_db()
    rows, off = [], 0
    while True:
        q = (db.client.table(TABLE).select("*").gte("registered_at", start_iso)
             .order("registered_at").order("id").range(off, off + 999).execute())
        rows += q.data or []
        if len(q.data or []) < 1000:
            return rows
        off += 1000


def fetch_candles(symbol: str, tf: str, since: pd.Timestamp, until: pd.Timestamp, ex=None) -> pd.DataFrame:
    """Velas públicas de Binance spot (ccxt síncrono, sin key), paginadas de a 1000."""
    import ccxt
    ex = ex or ccxt.binance({"enableRateLimit": True})
    rows, cur = [], int(since.timestamp() * 1000)
    stop = int(until.timestamp() * 1000)
    while cur < stop:
        chunk = ex.fetch_ohlcv(symbol, tf, since=cur, limit=1000)
        if not chunk:
            break
        rows += chunk
        nxt = chunk[-1][0] + TF_MINUTES[tf] * 60_000
        if nxt <= cur:
            break
        cur = nxt
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    if df.empty:
        return df
    df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("ts"), unit="ms", utc=True))
    return df[~df.index.duplicated(keep="last")].sort_index()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--signals", default="", help="JSON con filas de candle_shadow_signals (si no, se leen de la DB)")
    ap.add_argument("--start", default="", help="ISO UTC; por defecto data/e12_shadow_start.json")
    ap.add_argument("--end", default="", help="ISO UTC; por defecto ahora (tope: fecha de evaluación)")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    if a.start:
        start = pd.Timestamp(a.start)
    elif START_FILE.exists():
        start = pd.Timestamp(json.loads(START_FILE.read_text(encoding="utf-8"))["start"])
    else:
        sys.exit("Falta el inicio: pasá --start o ejecutá el registrador (data/e12_shadow_start.json).")
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    now = pd.Timestamp(datetime.now(timezone.utc))
    end = pd.Timestamp(a.end) if a.end else min(now, pd.Timestamp(EVAL_DATE))
    end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
    rows = json.loads(Path(a.signals).read_text(encoding="utf-8")) if a.signals else load_signals_db(start.isoformat())
    signals = parse_signals(rows)
    candles = {}
    for sym in SYMBOLS:
        for tf in TIMEFRAMES:
            since = start.floor(f"{TF_MINUTES[tf]}min") - 160 * _td(tf)
            try:
                candles[(sym, tf)] = fetch_candles(sym, tf, since, end + HORIZON * _td(tf))
            except Exception as e:
                print(f"[aviso] sin velas {sym} {tf}: {e}", file=sys.stderr)
    rep = build_report(signals, candles, start, end, now=now)
    print(format_table(rep))
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()

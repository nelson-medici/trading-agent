"""
Informe descriptivo del laboratorio 1m del scalper (tabla `scalper_lab_signals`, migración 021).

Lee SOLO columnas livianas (signal, direction, symbol, outcome) de las filas resueltas y agrega por
(señal, dirección) y por (señal, dirección, símbolo): n, tasa de acierto de fwd 15m > 0 con IC Wilson 95 %,
retorno neto medio de la salida simulada de producción (taker y maker), fwd medio a 5/15/30/60 min y una bandera
Benjamini-Hochberg (q = 0,05) sobre un t-test unilateral de "retorno neto maker medio > 0".
Es descriptivo: no cambia reglas ni parámetros.

Uso, desde engine/:
  python scripts/scalper_lab_report.py [--since ISO] [--rows rows.json] [--min-n 1]
Las funciones de cálculo son puras (sin I/O); el I/O está en load_rows_db / main.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TABLE = "scalper_lab_signals"
BH_Q = 0.05
FWD = (5, 15, 30, 60)


# ------------------------------------------------------------------ estadística (pura)

def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Intervalo de Wilson 95 % para una proporción k/n."""
    if n <= 0:
        return (float("nan"), float("nan"))
    ph = k / n
    den = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / den
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def _betacf(a: float, b: float, x: float) -> float:
    tiny, qab, qap, qam = 1e-30, a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    """Beta incompleta regularizada I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def t_pvalue_greater(x: np.ndarray) -> float | None:
    """p unilateral de H1: media > 0 (t de Student, sin scipy). None si n < 3 o varianza 0."""
    x = np.asarray(x, float)
    n = len(x)
    if n < 3:
        return None
    sd = float(x.std(ddof=1))
    if sd <= 0 or not math.isfinite(sd):
        return None
    t = float(x.mean()) / (sd / math.sqrt(n))
    df = n - 1
    p_two = _betainc(df / 2, 0.5, df / (df + t * t))      # P(|T| > |t|)
    return p_two / 2 if t > 0 else 1 - p_two / 2


def benjamini_hochberg(pvals: list[float | None], q: float = BH_Q) -> list[bool]:
    """BH sobre las pruebas con p válido; las None no rechazan y no cuentan en m."""
    idx = [i for i, p in enumerate(pvals) if p is not None]
    m = len(idx)
    out = [False] * len(pvals)
    if m == 0:
        return out
    order = sorted(idx, key=lambda i: pvals[i])
    kmax = 0
    for rank, i in enumerate(order, 1):
        if pvals[i] <= q * rank / m:
            kmax = rank
    for i in order[:kmax]:
        out[i] = True
    return out


# ------------------------------------------------------------------ agregación (pura)

def _mean(v: list[float]) -> float | None:
    return float(np.mean(v)) if v else None


def group_stats(rows: list[dict]) -> dict:
    """Métricas de un grupo de filas resueltas con outcome.status == 'ok'."""
    oc = [r["outcome"] for r in rows]
    f15 = [o["fwd_15"] for o in oc if o.get("fwd_15") is not None]
    k = sum(1 for v in f15 if v > 0)
    lo, hi = wilson(k, len(f15))
    nm = [o["net_maker"] for o in oc if o.get("net_maker") is not None]
    nt = [o["net_taker"] for o in oc if o.get("net_taker") is not None]
    st = {
        "n": len(oc), "win15": (k / len(f15)) if f15 else None, "wilson_lo": lo, "wilson_hi": hi,
        "net_taker": _mean(nt), "net_maker": _mean(nm), "n_sim": len(nm),
        "p_maker": t_pvalue_greater(np.array(nm)) if nm else None,
    }
    for m in FWD:
        st[f"fwd_{m}"] = _mean([o[f"fwd_{m}"] for o in oc if o.get(f"fwd_{m}") is not None])
    return st


def first_per_hour(rows: list[dict], minutes: int = 60) -> list[dict]:
    """Una señal por (símbolo, señal, dirección) cada `minutes`: la misma señal en velas seguidas comparte
    ventana y no es independiente (como en producción: un trade a la vez por sesión). Sin esto los p-valores
    salen demasiado chicos."""
    out, last = [r for r in rows if not r.get("bar_open_time")], {}
    for r in sorted((r for r in rows if r.get("bar_open_time")), key=lambda r: pd.Timestamp(r["bar_open_time"])):
        k = (r["symbol"], r["signal"], int(r["direction"]))
        t = pd.Timestamp(r["bar_open_time"])
        if k in last and t - last[k] < pd.Timedelta(minutes=minutes):
            continue
        last[k] = t
        out.append(r)
    return out


def build_report(rows: list[dict], min_n: int = 1) -> dict:
    """rows: filas con signal, direction, symbol, outcome(jsonb). Ignora no resueltas / no_data."""
    ok = first_per_hour([r for r in rows if isinstance(r.get("outcome"), dict) and r["outcome"].get("status") == "ok"])
    n_nodata = sum(1 for r in rows if isinstance(r.get("outcome"), dict) and r["outcome"].get("status") == "no_data")
    groups: dict[tuple, list[dict]] = {}
    for r in ok:
        d = 1 if int(r["direction"]) > 0 else -1
        groups.setdefault((r["signal"], d), []).append(r)
        groups.setdefault((r["signal"], d, r["symbol"]), []).append(r)
    entries = [{"key": k, **group_stats(v)} for k, v in sorted(groups.items(), key=lambda kv: tuple(map(str, kv[0])))
               if len(v) >= min_n]
    flags = benjamini_hochberg([e["p_maker"] for e in entries], BH_Q)
    for e, f in zip(entries, flags):
        e["bh"] = f
    return {"n_ok": len(ok), "n_no_data": n_nodata, "entries": entries}


def _pct(v: float | None, d: int = 3) -> str:
    return "   n/a" if v is None else f"{v * 100:+.{d}f}%"


def format_table(rep: dict) -> str:
    head = (f"{'señal':<18}{'dir':>4} {'símbolo':<10}{'n':>6} {'win15b':>6} {'Wilson95':>11} "
            f"{'neto_tk':>9}{'neto_mk':>9}{'f5':>8}{'f15':>8}{'f30':>8}{'f60':>8} BH")
    lines = [f"Laboratorio 1m del scalper: {rep['n_ok']} señales resueltas, {rep['n_no_data']} sin datos "
             f"(BH q={BH_Q}: t-test unilateral neto maker > 0; descriptivo).", head, "-" * len(head)]
    for e in rep["entries"]:
        k = e["key"]
        w = "  n/a" if e["win15"] is None else f"{e['win15'] * 100:5.1f}%"
        ci = f"{e['wilson_lo'] * 100:4.0f}-{e['wilson_hi'] * 100:3.0f}" if e["win15"] is not None else "n/a"
        lines.append(f"{k[0]:<18}{'L' if k[1] > 0 else 'S':>4} {(k[2] if len(k) > 2 else '*'):<10}{e['n']:>6} {w:>6} "
                     f"{ci:>11} {_pct(e['net_taker']):>9}{_pct(e['net_maker']):>9}"
                     f"{_pct(e['fwd_5']):>8}{_pct(e['fwd_15']):>8}{_pct(e['fwd_30']):>8}{_pct(e['fwd_60']):>8} "
                     f"{'*' if e['bh'] else ''}")
    return "\n".join(lines)


# ------------------------------------------------------------------ I/O

def load_rows_db(since_iso: str | None) -> list[dict]:
    """Lee solo columnas livianas de filas resueltas, paginado (orden estable)."""
    from src.core.db import get_db
    db = get_db()
    rows, off = [], 0
    while True:
        q = db.client.table(TABLE).select("signal,direction,symbol,outcome").not_.is_("resolved_at", "null")
        if since_iso:
            q = q.gte("registered_at", since_iso)
        data = q.order("registered_at").order("id").range(off, off + 999).execute().data or []
        rows += data
        if len(data) < 1000:
            return rows
        off += 1000


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--since", default=None, help="ISO: solo señales registradas desde ahí")
    ap.add_argument("--rows", default=None, help="JSON exportado en vez de leer la DB")
    ap.add_argument("--min-n", type=int, default=1)
    a = ap.parse_args()
    rows = json.loads(Path(a.rows).read_text(encoding="utf-8")) if a.rows else load_rows_db(a.since)
    print(format_table(build_report(rows, a.min_n)))


if __name__ == "__main__":
    main()

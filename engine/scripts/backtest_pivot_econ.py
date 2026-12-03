"""
Backtest económico del detector de pisos y techos (modelo B) — preregistrado en
claude/pivot-economic-prereg-20261203.md. Parámetros en P: no se tocan después de ver resultados
(un cambio de parámetros = nueva variante = nuevo ensayo en el registro).

Reglas (decisión al cierre de t, ejecución en la apertura de t+1, costo por lado en P):
  ENTRADA : prob(piso reciente no confirmado) >= umbral causal  Y  EMA20 <= EMA50.
  STOP    : mínimo de las últimas 10 velas (conocido en t). Si abre por debajo, no se entra.
  SALIDA  : prob(techo reciente no confirmado) >= umbral causal Y EMA20 > EMA50, o cruce EMA20/50 a la baja,
            o stop (intradía; si abre por debajo del stop se sale a la apertura).
  Umbral causal = cuantil 0,90 de las probabilidades fuera de muestra ANTERIORES a t (expansivo, mín. 250).
Modelos: gradient boosting walk-forward anual con purga de 90 días antes de cada año de prueba.

Controles: línea base EMA20/50 y comprar y mantener sobre la misma ventana; placebo de entradas al azar con las
mismas salidas; holdout sellado (--final, una sola vez, queda en data/holdout_ledger.jsonl); registro de
ensayos (data/trial_registry.jsonl); p-valor bootstrap con corrección de Bonferroni por número de ensayos.

Uso: python scripts/backtest_pivot_econ.py --data-dir <dir con SYMBOL_1d.pkl> [--out res.json] [--final]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_pivots as sp  # noqa: E402  (features y etiquetas del estudio preregistrado)

# ---------------- PARÁMETROS PREREGISTRADOS ----------------
P = dict(
    family="pivot_econ_v1", zz=0.15, look=10, first_year=2018, purge_days=90,
    alert_q=0.90, min_obs_q=250, stop_lookback=10, cost_side=0.001,
    holdout_start="2025-06-01", placebo_draws=200, placebo_seed=20261203,
    boot=2000, boot_seed=7,
    crypto=["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD", "BNB-USD"],
    equities=["SPY", "QQQ", "AAPL", "NVDA", "TSLA"],
    # ensayos ya consumidos sobre estos datos: 10 (estudio de tramos EMA) + 8 (modelos A/B × 2 clases)
    prior_trials={"swing_ema": 10, "pivot_models": 8},
)
assert sp.ZZ == P["zz"] and sp.LOOK == P["look"], "study_pivots cambió: el preregistro ya no corresponde"

ENGINE = Path(__file__).resolve().parents[1]
LEDGER = ENGINE / "data" / "holdout_ledger.jsonl"
REGISTRY = ENGINE / "data" / "trial_registry.jsonl"


# ---------------- infraestructura de control ----------------
def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _git() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ENGINE, capture_output=True,
                              text=True, timeout=10).stdout.strip() or "n/d"
    except Exception:
        return "n/d"


def _params_hash() -> str:
    keys = {k: v for k, v in P.items() if k not in ("prior_trials",)}
    return hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()[:12]


def _append(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def register_trial(mode: str) -> int:
    _append(REGISTRY, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "family": P["family"], "params_hash": _params_hash(),
                       "mode": mode, "git": _git(), "script_sha": _sha(Path(__file__))})
    distinct = {r["params_hash"] for r in _read(REGISTRY) if r["family"] == P["family"]}
    return sum(P["prior_trials"].values()) + 2 * len(distinct)  # ×2 clases


def seal_holdout(allow_burned: bool) -> None:
    prev = [r for r in _read(LEDGER) if r.get("family") == P["family"] and r.get("event") == "final"]
    if prev and not allow_burned:
        sys.exit(f"HOLDOUT QUEMADO: ya se evaluó {P['family']} el {prev[0]['ts']}. "
                 "Un candidato se evalúa una sola vez; ajustar tras verlo exige datos nuevos (--allow-burned lo registra como reuso).")
    _append(LEDGER, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "family": P["family"], "event": "final" if not prev else "final_reuse",
                     "params_hash": _params_hash(), "holdout_start": P["holdout_start"], "git": _git(),
                     "script_sha": _sha(Path(__file__))})


# ---------------- modelos fuera de muestra ----------------
def oos_probs(X: pd.DataFrame, y: pd.Series, dates: pd.Series) -> pd.Series:
    probs = pd.Series(np.nan, index=X.index)
    ok = X.notna().all(axis=1) & y.notna()
    for yr in range(P["first_year"], int(dates.max().year) + 1):
        start, end = pd.Timestamp(f"{yr}-01-01"), pd.Timestamp(f"{yr + 1}-01-01")
        tr = ok & (dates < start - pd.Timedelta(days=P["purge_days"]))
        te = ok & (dates >= start) & (dates < end)
        if tr.sum() < 500 or te.sum() < 50 or y[tr].nunique() < 2:
            continue
        clf = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=2.0,
                                             min_samples_leaf=40, random_state=0)
        clf.fit(X[tr], y[tr])
        probs[te] = clf.predict_proba(X[te])[:, 1]
    return probs


# ---------------- simulador ----------------
def simulate(o, h, l, c, enter, stop, exit_, cost):
    """Decisión al cierre de i, ejecución en la apertura de i+1. Devuelve retornos diarios, trades, días en posición.
    trades: (i_entrada, i_salida, retorno_neto, motivo)."""
    n = len(c)
    daily = np.zeros(n)
    inpos = np.zeros(n, dtype=bool)
    trades = []
    pos = False
    entry_px = stop_lvl = ref = 0.0
    entry_i = -1
    pend_enter = pend_exit = False
    pend_stop = 0.0
    for i in range(n):
        was = pos
        exited = False
        if pend_exit and pos:
            px = o[i] * (1 - cost)
            daily[i] = px / ref - 1
            trades.append((entry_i, i, px / entry_px - 1, "signal"))
            pos, exited = False, True
        elif pend_enter and not pos and o[i] > pend_stop:
            entry_px = o[i] * (1 + cost)
            stop_lvl, entry_i, pos, ref = pend_stop, i, True, entry_px
        pend_enter = pend_exit = False
        if pos and not exited:
            if l[i] <= stop_lvl:
                px = min(o[i], stop_lvl) * (1 - cost)
                daily[i] = px / ref - 1
                trades.append((entry_i, i, px / entry_px - 1, "stop"))
                pos = False
            else:
                daily[i] = c[i] / ref - 1
                ref = c[i]
        inpos[i] = was or pos or (exited)
        if i < n - 1:
            if pos and exit_[i]:
                pend_exit = True
            elif (not pos) and enter[i] and np.isfinite(stop[i]) and stop[i] < c[i]:
                pend_enter, pend_stop = True, stop[i]
    if pos:
        px = c[-1] * (1 - cost)
        trades.append((entry_i, n - 1, px / entry_px - 1, "open_end"))
        daily[-1] = (1 + daily[-1]) * (1 - cost) - 1
    return daily, trades, inpos


# ---------------- estadística ----------------
def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    ctr = (p + z * z / (2 * n)) / d
    hw = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (float(ctr - hw), float(ctr + hw))


def trade_stats(rets: list[float], rng: np.random.Generator) -> dict:
    x = np.asarray(rets, dtype=float)
    n = len(x)
    if n == 0:
        return {"n": 0}
    wins, losses = x[x > 0], x[x <= 0]
    boots = rng.choice(x, size=(P["boot"], n), replace=True).mean(axis=1) if n > 1 else np.array([x.mean()])
    return {"n": n, "win_rate": float((x > 0).mean()), "win_ci95": wilson(int((x > 0).sum()), n),
            "mean_net": float(x.mean()), "mean_ci95": [float(np.quantile(boots, .025)), float(np.quantile(boots, .975))],
            "median": float(np.median(x)), "p_boot_le0": float((boots <= 0).mean()),
            "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
            "avg_win": float(wins.mean()) if len(wins) else None, "avg_loss": float(losses.mean()) if len(losses) else None}


def curve_stats(r: pd.Series, ppy: int) -> dict:
    r = r.dropna()
    if len(r) < 30:
        return {"days": int(len(r))}
    eq = (1 + r).cumprod()
    yrs = len(r) / ppy
    return {"days": int(len(r)), "mult": float(eq.iloc[-1]), "cagr": float(eq.iloc[-1] ** (1 / yrs) - 1),
            "max_dd": float((eq / eq.cummax() - 1).min()),
            "sharpe": float(r.mean() / r.std() * np.sqrt(ppy)) if r.std() > 0 else None}


# ---------------- por activo ----------------
def sleeve(g: pd.DataFrame, rng_seed: int) -> dict:
    g = g.sort_values("date").reset_index(drop=True)
    dates = g["date"]
    o, h, l, c = (g[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    q, mo = P["alert_q"], P["min_obs_q"]
    thr_lo = g["p_low"].expanding(min_periods=mo).quantile(q).shift(1)
    thr_hi = g["p_high"].expanding(min_periods=mo).quantile(q).shift(1)
    t0s = thr_lo.first_valid_index()
    if t0s is None:
        return {}
    bull = g["ema_bull"].to_numpy() == 1
    enter = ((g["p_low"] >= thr_lo) & ~bull).to_numpy()
    exit_ = (((g["p_high"] >= thr_hi) & bull) | (g["ema_cross_dn"] == 1)).to_numpy()
    stop = g["Low"].rolling(P["stop_lookback"]).min().to_numpy()
    cross_up = (g["ema_cross_up"] == 1).to_numpy()
    cross_dn = (g["ema_cross_dn"] == 1).to_numpy()
    s = int(t0s)
    sl = slice(s, None)
    d = dates.iloc[sl].reset_index(drop=True)
    args = (o[sl], h[sl], l[sl], c[sl])
    out = {"t0": str(d.iloc[0].date()), "dates": d}
    out["strat"] = simulate(*args, enter[sl], stop[sl], exit_[sl], P["cost_side"])
    out["ema"] = simulate(*args, cross_up[sl], np.zeros(len(d)), cross_dn[sl], P["cost_side"])
    bh = pd.Series(c[sl]).pct_change().fillna(0.0).to_numpy().copy()
    bh[0] = -P["cost_side"]  # costo de entrada
    out["bh"] = bh
    # placebo: entradas al azar con la misma frecuencia por activo, mismas salidas y stops
    n_tr = len(out["strat"][1])
    elig = max(int((~out["strat"][2]).sum()), 1)
    p_enter = min(n_tr / elig, 1.0)
    rng = np.random.default_rng(rng_seed)
    pl = []
    for _ in range(P["placebo_draws"]):
        e = rng.random(len(d)) < p_enter
        _, tr, _ = simulate(*args, e, stop[sl], exit_[sl], P["cost_side"])
        pl.append([(d.iloc[t[0]], t[2]) for t in tr])
    out["placebo"] = pl
    out["n_alerts"] = int(np.nansum(enter[sl]))
    return out


def attribute(trades, dates, lo=None, hi=None):
    res = []
    for (i, j, r, why) in trades:
        di = dates.iloc[i]
        if (lo is None or di >= lo) and (hi is None or di < hi):
            res.append((r, why, int(j - i + 1)))
    return res


def run_class(name: str, symbols: list[str], data_dir: Path, ppy: int, final: bool) -> dict:
    frames, feat_cols = [], None
    for sym in symbols:
        p = data_dir / f"{sym}_1d.pkl"
        if not p.exists():
            print(f"  falta {p}")
            continue
        df = pd.read_pickle(p)
        df.index = pd.to_datetime(df.index)
        F, L = sp.features(df), sp.labels(df)
        feat_cols = list(F.columns)
        g = pd.concat([df[["Open", "High", "Low", "Close"]], F, L], axis=1)
        g["symbol"] = sym
        g.index.name = "date"
        frames.append(g)
    all_ = pd.concat(frames).reset_index().sort_values(["symbol", "date"]).reset_index(drop=True)
    X, dts = all_[feat_cols], all_["date"]
    print(f"[{name}] entrenando modelos walk-forward (piso y techo)…")
    all_["p_low"] = oos_probs(X, all_["low_behind_unconfirmed"], dts)
    all_["p_high"] = oos_probs(X, all_["high_behind_unconfirmed"], dts)
    hold = pd.Timestamp(P["holdout_start"])
    sl = {}
    for k, (sym, g) in enumerate(all_.groupby("symbol", sort=False)):
        r = sleeve(g, P["placebo_seed"] + k)
        if r:
            sl[sym] = r
    rng = np.random.default_rng(P["boot_seed"])
    periods = {"dev": (None, hold)}
    if final:
        periods["holdout"] = (hold, None)
    res = {"symbols": {s: {"t0": v["t0"], "alerts": v["n_alerts"], "trades": len(v["strat"][1])} for s, v in sl.items()}}
    for per, (lo, hi) in periods.items():
        block = {}
        for key in ("strat", "ema"):
            allt = [t for v in sl.values() for t in attribute(v[key][1], v["dates"], lo, hi)]
            ts = trade_stats([t[0] for t in allt], rng)
            if allt:
                ts["avg_hold_days"] = float(np.mean([t[2] for t in allt]))
                ts["exits"] = {w: sum(1 for t in allt if t[1] == w) for w in ("signal", "stop", "open_end")}
            block[f"trades_{key}"] = ts
        # placebo (media por trade) vs estrategia
        pm = []
        for dr in range(P["placebo_draws"]):
            xs = [r for v in sl.values() for (di, r) in v["placebo"][dr] if (lo is None or di >= lo) and (hi is None or di < hi)]
            pm.append(np.mean(xs) if xs else np.nan)
        pm = np.array(pm)
        sm = block["trades_strat"].get("mean_net")
        block["placebo"] = {"mean_of_means": float(np.nanmean(pm)), "p95": float(np.nanquantile(pm, .95)),
                            "p_placebo_ge_strat": float(np.nanmean(pm >= sm)) if sm is not None else None}
        # curvas equiponderadas
        def comb(key):
            ser = {}
            for s, v in sl.items():
                arr = v[key][0] if key != "bh" else v["bh"]
                ser[s] = pd.Series(arr, index=v["dates"])
            df_ = pd.DataFrame(ser)
            m = pd.Series(True, index=df_.index)
            if lo is not None:
                m &= df_.index >= lo
            if hi is not None:
                m &= df_.index < hi
            return df_[m].mean(axis=1, skipna=True)
        block["curve"] = {k: curve_stats(comb(k), ppy) for k in ("strat", "ema", "bh")}
        res[per] = block
    return res


def report(cls: str, res: dict, n_trials: int) -> None:
    print(f"\n================ {cls.upper()} ================")
    for per in ("dev", "holdout"):
        if per not in res:
            continue
        b = res[per]
        print(f"\n--- {per} ---")
        for key, lab in (("trades_strat", "Detector B"), ("trades_ema", "EMA 20/50")):
            t = b[key]
            if t.get("n", 0) == 0:
                print(f"{lab}: sin operaciones"); continue
            pf = f"{t['profit_factor']:.2f}" if t.get("profit_factor") else "n/d"
            print(f"{lab}: n={t['n']}  win {t['win_rate']:.0%} {tuple(round(x, 2) for x in t['win_ci95'])}  "
                  f"media neta {t['mean_net']:+.2%} IC95 [{t['mean_ci95'][0]:+.2%}, {t['mean_ci95'][1]:+.2%}]  PF {pf}  "
                  f"p_boot {t['p_boot_le0']:.3f}  Bonferroni(N={n_trials}) {min(1.0, t['p_boot_le0'] * n_trials):.3f}  "
                  f"días prom {t.get('avg_hold_days', 0):.0f}  salidas {t.get('exits')}")
        pl = b["placebo"]
        print(f"Placebo (entradas al azar, mismas salidas): media {pl['mean_of_means']:+.2%}  p95 {pl['p95']:+.2%}  "
              f"fracción de sorteos ≥ detector: {pl['p_placebo_ge_strat']}")
        for k, lab in (("strat", "Detector B"), ("ema", "EMA 20/50"), ("bh", "Mantener")):
            c = b["curve"][k]
            if "mult" in c:
                print(f"  curva {lab:11s} ×{c['mult']:.2f}  CAGR {c['cagr']:+.1%}  caída máx {c['max_dd']:.0%}  Sharpe {c['sharpe']:.2f}  ({c['days']} días)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--final", action="store_true", help="evalúa el holdout (una sola vez; queda sellado en el ledger)")
    ap.add_argument("--allow-burned", action="store_true")
    a = ap.parse_args()
    n_trials = register_trial("final" if a.final else "dev")
    if a.final:
        seal_holdout(a.allow_burned)
    data_dir = Path(a.data_dir)
    out = {"family": P["family"], "params_hash": _params_hash(), "git": _git(), "script_sha": _sha(Path(__file__)),
           "n_trials_total": n_trials, "params": {k: v for k, v in P.items()}, "holdout_evaluated": a.final}
    for cls, syms, ppy in (("crypto", P["crypto"], 365), ("equities", P["equities"], 252)):
        r = run_class(cls, syms, data_dir, ppy, a.final)
        out[cls] = r
        report(cls, r, n_trials)
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        print("\nresultados:", a.out)


if __name__ == "__main__":
    main()

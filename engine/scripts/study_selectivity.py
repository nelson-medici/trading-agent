"""
Experimento 1 — Curva de selectividad. Preregistro: docs/prereg-selectividad-20261204.md

Pregunta: ¿existe un umbral de probabilidad a partir del cual la precisión triple-barrier (R=1) supera
el 90 % con cobertura ≥ 2 %? Mide precisión, cobertura, n, Wilson 95 % y EV neto por τ.

Uso:
  python scripts/study_selectivity.py --data-dir data/daily                 # desarrollo (< 2025-07-01)
  python scripts/study_selectivity.py --data-dir data/daily --leak-check    # control del instrumento
  python scripts/study_selectivity.py --data-dir data/daily --holdout       # UNA sola vez; queda registrado
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.study_pivots import features  # noqa: E402  (las 18 features declaradas)
from src.research.triple_barrier import triple_barrier_labels  # noqa: E402

HOLDOUT_START = pd.Timestamp("2025-07-01", tz="UTC")
COST_RT = 0.002
K_SIGMA = 1.5
TAUS = [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95]
GROUPS = {
    "cripto-1d": (["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD", "BNB-USD"], "1d", [3, 7, 14]),
    "equities-1d": (["SPY", "QQQ", "AAPL", "NVDA", "TSLA"], "1d", [3, 7, 14]),
    "btc-1h": (["BTC-USD"], "1h", [4, 12, 24]),
}
PARAMS = dict(max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=2.0, min_samples_leaf=40)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


REGISTRY = Path(__file__).resolve().parents[1] / "docs" / "trial_registry.jsonl"  # versionado en git


def registry_append(data_dir: Path, entry: dict) -> None:
    """Registro de ensayos (preregistro: todo ensayo queda anotado, incluidos los descartados)."""
    entry = {"ts": datetime.now(timezone.utc).isoformat(), **entry}
    with open(REGISTRY, "a") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def load_group(data_dir: Path, symbols: list[str], tf: str, H: int, leak: bool) -> pd.DataFrame:
    frames = []
    for sym in symbols:
        p = data_dir / f"{sym}_{tf}.pkl"
        if not p.exists():
            print("falta", p); continue
        df = pd.read_pickle(p)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        F = features(df)
        vol = np.log(df["Close"] / df["Close"].shift(1)).rolling(20).std()
        tb = triple_barrier_labels(df["Close"], vol=vol, pt_sl=(K_SIGMA, K_SIGMA), max_holding=H)
        g = pd.concat([F, tb], axis=1)
        g["last_up"] = (df["Close"] > df["Close"].shift(1)).astype(int)
        if leak:
            g["LEAK_future_ret"] = df["Close"].shift(-H) / df["Close"] - 1  # control: debe ser rechazado
        g["symbol"] = sym
        frames.append(g)
    all_ = pd.concat(frames).reset_index().rename(columns={"index": "date", "Date": "date", "Datetime": "date"})
    return all_.sort_values(["symbol", "date"]).reset_index(drop=True)


def walk_forward_probs(all_: pd.DataFrame, feat_cols: list[str], y: pd.Series, tf: str, holdout: bool) -> pd.Series:
    """Probabilidades OOS. Diario: anual. 1h: trimestral. Desarrollo excluye holdout; --holdout entrena con todo < corte y predice holdout."""
    probs = pd.Series(np.nan, index=all_.index)
    ok = all_[feat_cols].notna().all(axis=1) & y.notna()
    dates = all_["date"]
    if holdout:
        tr = ok & (dates < HOLDOUT_START)
        te = ok & (dates >= HOLDOUT_START)
        if y[tr].nunique() == 2 and te.sum() > 0:
            clf = HistGradientBoostingClassifier(**PARAMS).fit(all_.loc[tr, feat_cols], y[tr])
            probs[te] = clf.predict_proba(all_.loc[te, feat_cols])[:, 1]
        return probs
    dev = ok & (dates < HOLDOUT_START)
    period = dates.dt.year if tf == "1d" else dates.dt.to_period("Q").astype(str)
    for per in sorted(period[dev].unique()):
        if tf == "1d" and per < 2019:
            continue
        tr, te = dev & (period < per), dev & (period == per)
        if tr.sum() < 500 or te.sum() < 50 or y[tr].nunique() < 2:
            continue
        clf = HistGradientBoostingClassifier(**PARAMS).fit(all_.loc[tr, feat_cols], y[tr])
        probs[te] = clf.predict_proba(all_.loc[te, feat_cols])[:, 1]
    return probs


def curve(all_: pd.DataFrame, p_up: pd.Series, p_dn: pd.Series) -> list[dict]:
    m = p_up.notna() & p_dn.notna()
    lab, ret = all_.loc[m, "barrier_label"].to_numpy(), all_.loc[m, "barrier_return"].to_numpy()
    pu, pdn = p_up[m].to_numpy(), p_dn[m].to_numpy()
    N = int(m.sum())
    rows = []
    for tau in TAUS:
        long_ = pu >= tau
        short = (pdn >= tau) & ~long_
        emit = long_ | short
        n = int(emit.sum())
        hits = int(((long_) & (lab == 1)).sum() + ((short) & (lab == -1)).sum())
        net = np.concatenate([ret[long_] - COST_RT, -ret[short] - COST_RT]) if n else np.array([])
        lo, hi = wilson(hits, n)
        rows.append({"tau": tau, "n": n, "coverage": n / N if N else np.nan, "precision": hits / n if n else np.nan,
                     "wilson_lo": lo, "wilson_hi": hi, "ev_net_pct": float(net.mean() * 100) if n else np.nan,
                     "n_long": int(long_.sum()), "n_short": int(short.sum())})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/daily")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--leak-check", action="store_true")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    data_dir = Path(a.data_dir)
    prereg = Path(__file__).resolve().parents[1] / "docs" / "prereg-selectividad-20261204.md"
    prereg_hash = hashlib.sha256(prereg.read_bytes()).hexdigest()[:16] if prereg.exists() else "missing"
    mode = "leak-check" if a.leak_check else ("HOLDOUT" if a.holdout else "dev")
    registry_append(data_dir, {"experiment": "selectividad-v1", "mode": mode, "prereg_sha256_16": prereg_hash,
                               "k_sigma": K_SIGMA, "cost_rt": COST_RT, "taus": TAUS, "params": PARAMS})
    results = {"mode": mode, "prereg": prereg_hash, "groups": {}}
    alarm_fired = False

    for gname, (symbols, tf, Hs) in GROUPS.items():
        results["groups"][gname] = {}
        for H in Hs:
            all_ = load_group(data_dir, symbols, tf, H, a.leak_check)
            feat_cols = [c for c in all_.columns if c not in ("date", "symbol", "barrier_label", "barrier_return",
                                                              "barrier_bars", "barrier_exit", "last_up")]
            # Yahoo no entrega volumen horario de BTC (todo 0 → NaN): se excluyen las features de volumen en 1h
            if tf == "1h":
                feat_cols = [c for c in feat_cols if not c.startswith("volu")]
            y_up = (all_["barrier_label"] == 1).astype(float).where(all_["barrier_exit"] != "insufficient_data")
            y_dn = (all_["barrier_label"] == -1).astype(float).where(all_["barrier_exit"] != "insufficient_data")
            p_up = walk_forward_probs(all_, feat_cols, y_up, tf, a.holdout)
            p_dn = walk_forward_probs(all_, feat_cols, y_dn, tf, a.holdout)
            m = p_up.notna()
            if m.sum() < 100:
                print(f"{gname} H={H}: sin datos OOS suficientes"); continue
            auc_up = roc_auc_score(y_up[m], p_up[m]) if y_up[m].nunique() == 2 else np.nan
            base_up = float(y_up[m].mean())
            # naive: LONG si la última barra subió, SHORT si bajó
            lab = all_.loc[m, "barrier_label"].to_numpy(); lu = all_.loc[m, "last_up"].to_numpy()
            naive_hits = int(((lu == 1) & (lab == 1)).sum() + ((lu == 0) & (lab == -1)).sum())
            naive_prec = naive_hits / int(m.sum())
            rows = curve(all_, p_up, p_dn)
            # Regla de alarma del instrumento
            for r in rows:
                if r["coverage"] > 0.5 and r["precision"] > 0.75:
                    alarm_fired = True
            best = max((r for r in rows if r["coverage"] >= 0.02 and r["n"] >= 100), key=lambda r: r["precision"], default=None)
            results["groups"][gname][f"H{H}"] = {"n_oos": int(m.sum()), "auc_up": auc_up, "base_rate_up": base_up,
                                                 "naive_precision": naive_prec, "curve": rows, "best_at_cov2pct": best}
            print(f"\n== {gname} H={H} · n_oos={int(m.sum())} · AUC(+1)={auc_up:.3f} · base(+1)={base_up:.3f} · naive={naive_prec:.3f}")
            for r in rows:
                print(f"   τ={r['tau']:.2f}  n={r['n']:6d}  cob={r['coverage']*100:5.1f}%  prec={r['precision']:.3f}  "
                      f"[{r['wilson_lo']:.3f},{r['wilson_hi']:.3f}]  EVneto={r['ev_net_pct']:+.2f}%")
            if best:
                print(f"   → mejor con cobertura ≥2 %: τ={best['tau']} prec={best['precision']:.3f} lo={best['wilson_lo']:.3f} cob={best['coverage']*100:.1f}% EV={best['ev_net_pct']:+.2f}%")

    if a.leak_check:
        print("\nINSTRUMENTO:", "OK — la alarma rechazó el oráculo con fuga" if alarm_fired else "ROTO — la fuga pasó sin alarma")
        results["instrument_ok"] = alarm_fired
    elif alarm_fired:
        print("\n⚠️ ALARMA: precisión > 0,75 con cobertura > 50 % — revisar fuga antes de interpretar")
    registry_append(data_dir, {"experiment": "selectividad-v1", "mode": mode, "done": True, "alarm": alarm_fired})
    out = Path(a.out) if a.out else data_dir / f"selectivity_{mode}.json"
    out.write_text(json.dumps(results, indent=1, default=str))
    print("\nguardado:", out)


if __name__ == "__main__":
    main()

"""
Experimento 2 — Catálogo de eventos condicionales. Preregistro: docs/prereg-eventos-20261204.md

Hipótesis: la precisión triple-barrier (R=1, k=1,5σ) condicionada a eventos definidos ex ante es
mayor que la incondicional y, para algún evento, alcanza ≥ 0,90 con cobertura relevante.
Eventos y lados declarados abajo; ningún parámetro se ajusta. Corrección Bonferroni sobre 12 pruebas
(9 eventos, 3 con ambos lados). Desarrollo < 2025-07-01; holdout sellado igual que Exp. 1.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import binomtest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.study_pivots import features  # noqa: E402
from scripts.study_selectivity import HOLDOUT_START, COST_RT, K_SIGMA, wilson, registry_append  # noqa: E402
from src.research.triple_barrier import triple_barrier_labels  # noqa: E402

H = 7
GROUPS = {
    "cripto-1d": ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD", "BNB-USD"],
    "equities-1d": ["SPY", "QQQ", "AAPL", "NVDA", "TSLA"],
}


def events(df: pd.DataFrame, F: pd.DataFrame) -> dict[str, tuple[pd.Series, list[str]]]:
    c, o = df["Close"], df["Open"]
    r1 = c.pct_change()
    sig = np.log(c / c.shift(1)).rolling(20).std()
    z = r1 / sig
    e50 = c.ewm(span=50, adjust=False).mean()
    below50 = (c < e50)
    days_below = below50.groupby((below50 != below50.shift()).cumsum()).cumsum()
    cross_up = (c > e50) & (c.shift(1) <= e50.shift(1)) & (days_below.shift(1) >= 20)
    new_low30 = c <= c.rolling(30).min()
    return {
        "E1_capitulacion_z<=-2.5": (z <= -2.5, ["long"]),
        "E2_dia_anormal_z>=+2.5": (z >= 2.5, ["long", "short"]),
        "E3_min30_vela_verde": (new_low30.shift(1).fillna(False) & (c > o), ["long"]),
        "E4_racha_roja>=5": (F["red_streak"] >= 5, ["long"]),
        "E5_racha_verde>=5": (F["green_streak"] >= 5, ["short"]),
        "E6_dd_ath<=-50%_rsi<30": ((F["dd_ath"] <= -0.5) & (F["rsi14"] < 30), ["long"]),
        "E7_cruce_ema50_tras_20d": (cross_up, ["long"]),
        "E8_rsi>80": (F["rsi14"] > 80, ["short", "long"]),
        "E9_z<=-2.5_y_miedo_dd90<=-25%": ((z <= -2.5) & (F["dd_90"] <= -0.25), ["long"]),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/daily")
    ap.add_argument("--holdout", action="store_true")
    a = ap.parse_args()
    data_dir = Path(a.data_dir)
    mode = "HOLDOUT" if a.holdout else "dev"
    registry_append(data_dir, {"experiment": "eventos-v1", "mode": mode, "H": H, "k_sigma": K_SIGMA, "n_tests": 12})
    out = {"mode": mode, "H": H, "results": []}
    N_TESTS = 12
    for gname, symbols in GROUPS.items():
        rows = []
        for sym in symbols:
            df = pd.read_pickle(data_dir / f"{sym}_1d.pkl")
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            F = features(df)
            vol = np.log(df["Close"] / df["Close"].shift(1)).rolling(20).std()
            tb = triple_barrier_labels(df["Close"], vol=vol, pt_sl=(K_SIGMA, K_SIGMA), max_holding=H)
            ev = events(df, F)
            g = pd.concat([tb, F[["red_streak"]]], axis=1)
            g["symbol"] = sym
            for name, (mask, sides) in ev.items():
                g[name] = mask.fillna(False).astype(bool)
            rows.append(g)
        all_ = pd.concat(rows)
        all_ = all_[all_["barrier_exit"] != "insufficient_data"]
        sel = all_[all_.index < HOLDOUT_START] if not a.holdout else all_[all_.index >= HOLDOUT_START]
        base_up, base_dn = float((sel["barrier_label"] == 1).mean()), float((sel["barrier_label"] == -1).mean())
        print(f"\n### {gname} · n={len(sel)} · base long={base_up:.3f} · base short={base_dn:.3f} · H={H} · k={K_SIGMA}σ · costo {COST_RT*100:.1f}%")
        print(f"{'evento':34s} {'lado':5s} {'n':>6s} {'cob%':>6s} {'prec':>6s} {'wilson':>15s} {'EVneto%':>8s} {'p_bonf':>8s}")
        first_ev = events(pd.read_pickle(data_dir / f"{symbols[0]}_1d.pkl").pipe(lambda d: d.set_index(d.index.tz_localize('UTC') if d.index.tz is None else d.index)), F)
        for name in first_ev:
            for side in first_ev[name][1]:
                m = sel[name]
                n = int(m.sum())
                if n == 0:
                    continue
                lab = sel.loc[m, "barrier_label"].to_numpy()
                ret = sel.loc[m, "barrier_return"].to_numpy()
                hits = int((lab == 1).sum()) if side == "long" else int((lab == -1).sum())
                prec = hits / n
                base = base_up if side == "long" else base_dn
                net = (ret - COST_RT) if side == "long" else (-ret - COST_RT)
                lo, hi = wilson(hits, n)
                p = binomtest(hits, n, base, alternative="greater").pvalue if n > 0 else 1.0
                p_bonf = min(1.0, p * N_TESTS)
                flag = " ◄" if (lo > base and p_bonf < 0.05) else ""
                print(f"{name:34s} {side:5s} {n:6d} {n/len(sel)*100:6.2f} {prec:6.3f} [{lo:.3f},{hi:.3f}] {net.mean()*100:+8.2f} {p_bonf:8.3f}{flag}")
                out["results"].append({"group": gname, "event": name, "side": side, "n": n, "coverage": n / len(sel), "precision": prec,
                                       "wilson_lo": lo, "wilson_hi": hi, "ev_net_pct": float(net.mean() * 100), "base": base, "p_bonf": p_bonf})
    registry_append(data_dir, {"experiment": "eventos-v1", "mode": mode, "done": True})
    (data_dir / f"events_{mode}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()

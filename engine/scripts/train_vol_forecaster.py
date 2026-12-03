"""
Entrena y valida el pronóstico de eventos de volatilidad y escribe src/forecast/vol_model.json.

Valida hacia adelante (walk-forward con purga) antes de escribir: imprime AUC y calibración fuera
de muestra. Los coeficientes finales se ajustan con toda la historia.

Uso (desde engine/):  poetry run python scripts/train_vol_forecaster.py --days 730
Requiere scikit-learn solo para entrenar (pip install scikit-learn); el engine no lo necesita.
"""
import argparse, json, sys, warnings
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).resolve().parent))
from backtest_scalper import fetch  # noqa: E402
from src.forecast import volatility as vf  # noqa: E402

warnings.filterwarnings("ignore")
SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT", "LINK/USDT",
        "SUI/USDT", "NEAR/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT"]


def load(sym, days, cache):
    df = fetch(sym, "1h", days, cache)
    df = df.assign(ts=pd.to_datetime(df["ts"], utc=True)).set_index("ts")
    return df[~df.index.duplicated()]


def fit(x, y):
    mean, std = np.nanmean(x, axis=0), np.nanstd(x, axis=0)
    std[std == 0] = 1.0
    z = np.clip(np.nan_to_num((x - mean) / std, nan=0.0), -6, 6)
    lr = LogisticRegression(C=1.0, max_iter=500).fit(z, y)
    return {"mean": mean.tolist(), "std": std.tolist(), "coef": lr.coef_[0].tolist(), "intercept": float(lr.intercept_[0])}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=730)
    ap.add_argument("--cache", default=".bt_cache")
    ap.add_argument("--out", default=str(ROOT / "src" / "forecast" / "vol_model.json"))
    a = ap.parse_args()
    cache = Path(a.cache); cache.mkdir(exist_ok=True)
    H = vf.HORIZON_H

    btc = load("BTC/USDT", a.days, cache)
    frames = []
    for s in SYMS:
        df = btc if s == "BTC/USDT" else load(s, a.days, cache)
        if len(df) < vf.MIN_BARS + 500:
            print(f"  {s}: historia insuficiente, se omite"); continue
        f = vf.compute_features(df, btc)
        fh = df["high"][::-1].rolling(H).max()[::-1].shift(-1)
        fl = df["low"][::-1].rolling(H).min()[::-1].shift(-1)
        exc = np.maximum(np.log(fh / df["close"]), np.log(df["close"] / fl)) / (f["sigma_1h"] * np.sqrt(H))
        f["y"] = (exc >= vf.BARRIER).astype(float).where(exc.notna())
        f["symbol"] = s
        frames.append(f.dropna(subset=["y", "sigma_1h", "bbw_pct_30d"]))
    d = pd.concat(frames).sort_index()
    feats = [c for c in d.columns if c not in ("y", "symbol", "sigma_1h")]
    print(f"{len(d):,} observaciones · {d['symbol'].nunique()} activos · {d.index[0]:%Y-%m-%d} → {d.index[-1]:%Y-%m-%d} · tasa base {d['y'].mean()*100:.1f}%")

    # ── Validación hacia adelante ──
    times = d.index.unique().sort_values()
    edges = pd.date_range(times[int(len(times) * 0.4)], times[-1], periods=7)
    preds = []
    for a0, b0 in zip(edges[:-1], edges[1:]):
        tr, te = d[d.index < a0 - pd.Timedelta(hours=H + 1)], d[(d.index >= a0) & (d.index < b0)]
        m = fit(tr[feats].to_numpy(float), tr["y"].to_numpy())
        m["features"] = feats
        preds.append(pd.DataFrame({"p": vf.predict_proba(te, m), "y": te["y"], "symbol": te["symbol"]}))
    p = pd.concat(preds)
    auc = roc_auc_score(p["y"], p["p"])
    dec = p.groupby(pd.qcut(p["p"], 10, labels=False))[["p", "y"]].mean() * 100
    print(f"\nFuera de muestra: AUC {auc:.3f} (n={len(p):,})")
    print("Decil · probabilidad predicha → frecuencia real:")
    print("  " + "  ".join(f"{int(k)+1}: {r.p:.0f}%→{r.y:.0f}%" for k, r in dec.iterrows()))
    print("AUC por activo: " + "  ".join(f"{s.split('/')[0]} {roc_auc_score(g['y'], g['p']):.2f}" for s, g in p.groupby("symbol")))

    final = fit(d[feats].to_numpy(float), d["y"].to_numpy())
    final.update({"features": feats, "horizon_h": H, "barrier_sigma": vf.BARRIER, "base_rate": float(d["y"].mean()),
                  "oos_auc": round(float(auc), 4), "n_train": int(len(d)), "trained_at": datetime.now(timezone.utc).isoformat(),
                  "data_from": str(d.index[0]), "data_to": str(d.index[-1]),
                  "calibration_deciles": [{"pred": round(float(r.p), 1), "real": round(float(r.y), 1)} for _, r in dec.iterrows()]})
    Path(a.out).write_text(json.dumps(final, indent=1))
    print(f"\nModelo escrito en {a.out}")
    print("Peso de cada observable (estandarizado):")
    for name, c in sorted(zip(feats, final["coef"]), key=lambda t: -abs(t[1])):
        print(f"  {name:22s} {c:+.3f}")

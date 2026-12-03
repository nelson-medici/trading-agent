"""
Estudio de flujo por minuto — preregistrado en claude/microflow-study-20261203.md.

¿Las últimas 3/5/10/30 velas de 1 minuto y la presión compradora/vendedora agresora anticipan el
sentido del precio a 1/5/15/60 minutos? ¿Y es aprovechable neto de costos?

Datos: zips de data.binance.vision (klines 1m spot) en --data-dir, nombrados SYMBOL-1m-*.zip.
Uso:  python scripts/study_microflow.py --data-dir /ruta/klines --out resultados.json
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HORIZONS = (1, 5, 15, 60)
WINDOWS = (3, 5, 10, 30)
COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume",
        "trades", "taker_buy_base", "taker_buy_quote", "ignore"]


def load_symbol(data_dir: str, symbol: str) -> pd.DataFrame:
    frames = []
    for f in sorted(glob.glob(f"{data_dir}/{symbol}-1m-*.zip")):
        try:
            with zipfile.ZipFile(f) as z:
                name = z.namelist()[0]
                raw = z.read(name)
        except zipfile.BadZipFile:
            continue
        df = pd.read_csv(io.BytesIO(raw), header=None, names=COLS)
        if not np.issubdtype(df["open_time"].dtype, np.number):  # algunos archivos traen cabecera
            df = df[pd.to_numeric(df["open_time"], errors="coerce").notna()].astype({c: float for c in COLS if c != "ignore"})
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    # open_time puede venir en ms o µs según la fecha del archivo
    ot = df["open_time"].astype("int64")
    unit = "us" if ot.iloc[-1] > 10**15 else "ms"
    df["ts"] = pd.to_datetime(ot, unit=unit, utc=True)
    df = df.drop_duplicates("ts").sort_values("ts").set_index("ts")
    return df[["open", "high", "low", "close", "volume", "taker_buy_base"]].astype(float)


def features(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l, v, tb = df["close"], df["high"], df["low"], df["volume"], df["taker_buy_base"]
    sell = v - tb
    up = (c > df["open"]).astype(int)
    color = np.sign(c - df["open"])
    F = pd.DataFrame(index=df.index)
    vol_med240 = v.rolling(240).median()
    rng = (h - l)
    rng_med240 = rng.rolling(240).median()
    for k in WINDOWS:
        F[f"press_{k}"] = (tb.rolling(k).sum() - sell.rolling(k).sum()) / v.rolling(k).sum().replace(0, np.nan)
        F[f"ret_{k}"] = c / c.shift(k) - 1
        F[f"ups_{k}"] = up.rolling(k).sum() / k
        F[f"volspike_{k}"] = v.rolling(k).mean() / vol_med240.replace(0, np.nan)
        F[f"rangeexp_{k}"] = rng.rolling(k).mean() / rng_med240.replace(0, np.nan)
        hk, lk = h.rolling(k).max(), l.rolling(k).min()
        F[f"closepos_{k}"] = (c - lk) / (hk - lk).replace(0, np.nan)
    # racha de velas del mismo color (signo = color)
    streak = np.zeros(len(c))
    cur = 0
    cv = color.to_numpy()
    for i in range(len(cv)):
        cur = cur + 1 if i > 0 and cv[i] == cv[i - 1] and cv[i] != 0 else (1 if cv[i] != 0 else 0)
        streak[i] = cur * cv[i]
    F["streak"] = streak
    F["ret_60"] = c / c.shift(60) - 1
    F["ret_240"] = c / c.shift(240) - 1
    return F


def targets(df: pd.DataFrame) -> pd.DataFrame:
    c = df["close"]
    lr = np.log(c).diff()
    sigma1 = lr.rolling(60).std()
    T = pd.DataFrame(index=df.index)
    for hz in HORIZONS:
        fwd = c.shift(-hz) / c - 1
        T[f"fwd_{hz}"] = fwd
        T[f"fwdz_{hz}"] = fwd / (sigma1 * np.sqrt(hz))
        T[f"big_{hz}"] = (T[f"fwdz_{hz}"].abs() >= 1.5).astype(int)
    T["sigma1"] = sigma1
    return T


def univariate(F: pd.DataFrame, T: pd.DataFrame, symbol: str) -> list[dict]:
    out = []
    n = len(F)
    half = n // 2
    for hz in HORIZONS:
        y = T[f"fwdz_{hz}"]
        sel = np.arange(0, n, hz)  # no solapadas
        for col in F.columns:
            x = F[col]
            rows = []
            for part, idx in (("h1", sel[sel < half]), ("h2", sel[sel >= half])):
                xs, ys = x.iloc[idx], y.iloc[idx]
                m = xs.notna() & ys.notna() & np.isfinite(xs) & np.isfinite(ys)
                if m.sum() < 500:
                    rows.append((np.nan, np.nan, int(m.sum())))
                    continue
                r, p = stats.spearmanr(xs[m], ys[m])
                rows.append((float(r), float(p), int(m.sum())))
            (r1, p1, n1), (r2, p2, n2) = rows
            xs, ys = x.iloc[sel], y.iloc[sel]
            m = xs.notna() & ys.notna() & np.isfinite(xs) & np.isfinite(ys)
            r, p = stats.spearmanr(xs[m], ys[m]) if m.sum() > 500 else (np.nan, np.nan)
            out.append({"symbol": symbol, "horizon": hz, "feature": col, "rho": float(r), "p": float(p), "n": int(m.sum()),
                        "rho_h1": r1, "rho_h2": r2, "stable": bool(np.sign(r1) == np.sign(r2) and abs(r1) > 0.01 and abs(r2) > 0.01)})
    return out


def walk_forward_auc(F: pd.DataFrame, T: pd.DataFrame, symbol: str) -> list[dict]:
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.metrics import roc_auc_score
    except ImportError:
        return [{"symbol": symbol, "note": "sklearn no disponible"}]
    out = []
    months = F.index.to_period("M")
    uniq = sorted(months.unique())
    for hz in HORIZONS:
        sel = np.arange(0, len(F), hz)
        Xs, Ts, Ms = F.iloc[sel], T.iloc[sel], months[sel]
        for target, ycol in (("dir", f"fwdz_{hz}"), ("big", f"big_{hz}")):
            aucs = []
            for i in range(3, len(uniq)):
                tr = (Ms < uniq[i - 1]) | (Ms == uniq[i - 1])  # hasta el mes anterior
                tr = Ms <= uniq[i - 1]
                te = Ms == uniq[i]
                # purga: descartar el último día del entrenamiento para no filtrar objetivos solapados
                X_tr, y_raw_tr = Xs[tr], Ts.loc[tr, ycol]
                X_te, y_raw_te = Xs[te], Ts.loc[te, ycol]
                y_tr = (y_raw_tr > 0).astype(int) if target == "dir" else y_raw_tr.astype(int)
                y_te = (y_raw_te > 0).astype(int) if target == "dir" else y_raw_te.astype(int)
                m_tr = X_tr.notna().all(axis=1) & y_raw_tr.notna() & np.isfinite(X_tr).all(axis=1)
                m_te = X_te.notna().all(axis=1) & y_raw_te.notna() & np.isfinite(X_te).all(axis=1)
                if m_tr.sum() < 2000 or m_te.sum() < 300 or y_te[m_te].nunique() < 2:
                    continue
                clf = HistGradientBoostingClassifier(max_depth=4, learning_rate=0.05, max_iter=150, l2_regularization=1.0)
                clf.fit(X_tr[m_tr], y_tr[m_tr])
                aucs.append(float(roc_auc_score(y_te[m_te], clf.predict_proba(X_te[m_te])[:, 1])))
            if aucs:
                k = len(aucs) // 2
                out.append({"symbol": symbol, "horizon": hz, "target": target, "auc_mean": float(np.mean(aucs)),
                            "auc_h1": float(np.mean(aucs[:k])) if k else np.nan, "auc_h2": float(np.mean(aucs[k:])),
                            "folds": len(aucs), "auc_by_fold": [round(a, 3) for a in aucs]})
    return out


def economic_rule(F: pd.DataFrame, T: pd.DataFrame, df: pd.DataFrame, symbol: str) -> list[dict]:
    """Long si presión a 5 min en decil superior y volumen 5m >= 2x mediana; short en el inferior. Mantener h."""
    out = []
    press, spike = F["press_5"], F["volspike_5"]
    # deciles calculados con la primera mitad para no mirar el futuro
    half = len(F) // 2
    hi, lo = press.iloc[:half].quantile(0.9), press.iloc[:half].quantile(0.1)
    long_sig = (press >= hi) & (spike >= 2)
    short_sig = (press <= lo) & (spike >= 2)
    for hz in HORIZONS:
        fwd = T[f"fwd_{hz}"]
        # una señal por ventana de h minutos (no solapadas)
        sig = pd.Series(0, index=F.index)
        sig[long_sig] = 1
        sig[short_sig] = -1
        taken, last_i = [], -10**9
        s_np, f_np = sig.to_numpy(), fwd.to_numpy()
        for i in np.nonzero(s_np != 0)[0]:
            if i - last_i >= hz and np.isfinite(f_np[i]):
                taken.append(s_np[i] * f_np[i])
                last_i = i
        r = np.array(taken)
        if len(r) < 30:
            out.append({"symbol": symbol, "horizon": hz, "n": int(len(r)), "note": "pocas señales"})
            continue
        for cost_name, c_side in (("bruto", 0.0), ("futuros_maker_0.02", 0.0002), ("spot_taker_0.10", 0.001)):
            net = r - 2 * c_side
            t = float(net.mean() / (net.std(ddof=1) / np.sqrt(len(net)))) if net.std(ddof=1) > 0 else 0.0
            out.append({"symbol": symbol, "horizon": hz, "costs": cost_name, "n": int(len(net)),
                        "mean_pct": float(net.mean() * 100), "win_rate": float((net > 0).mean()), "t": t,
                        "h1_mean_pct": float(net[: len(net) // 2].mean() * 100), "h2_mean_pct": float(net[len(net) // 2:].mean() * 100)})
    return out


def bh_fdr(pvals: np.ndarray, q: float = 0.05) -> int:
    p = np.sort(pvals[np.isfinite(pvals)])
    m = len(p)
    if m == 0:
        return 0
    thresh = q * np.arange(1, m + 1) / m
    ok = np.nonzero(p <= thresh)[0]
    return int(ok.max() + 1) if len(ok) else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT,BNBUSDT")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    uni, wf, econ, meta = [], [], [], {}
    for sym in a.symbols.split(","):
        df = load_symbol(a.data_dir, sym)
        F, T = features(df), targets(df)
        meta[sym] = {"minutes": int(len(df)), "from": str(df.index[0]), "to": str(df.index[-1]),
                     "sigma1_median_pct": float(T["sigma1"].median() * 100)}
        print(f"{sym}: {len(df):,} minutos {df.index[0].date()} → {df.index[-1].date()} · σ(1m) mediana {T['sigma1'].median()*100:.3f}%")
        u = univariate(F, T, sym); uni += u
        best = sorted([x for x in u if x["stable"]], key=lambda x: -abs(x["rho"]))[:3]
        print("   univariado estable top:", [(x['feature'], x['horizon'], round(x['rho'], 3)) for x in best])
        w = walk_forward_auc(F, T, sym); wf += w
        print("   AUC walk-forward:", [(x.get('horizon'), x.get('target'), round(x.get('auc_mean', float('nan')), 3)) for x in w if 'auc_mean' in x])
        e = economic_rule(F, T, df, sym); econ += e
        print("   regla económica:", [(x['horizon'], x.get('costs'), round(x.get('mean_pct', float('nan')), 4), x['n']) for x in e if 'mean_pct' in x and x.get('costs') != 'bruto'])
    pv = np.array([x["p"] for x in uni])
    summary = {
        "tests_univariate": len(uni),
        "fdr_survivors_5pct": bh_fdr(pv),
        "stable_sign_both_halves": int(sum(1 for x in uni if x["stable"])),
        "expected_by_chance_stable": round(len(uni) * 0.5 * 0.5 * 0.5, 1),
        "auc_dir_by_horizon": {hz: float(np.mean([x["auc_mean"] for x in wf if x.get("target") == "dir" and x.get("horizon") == hz] or [np.nan])) for hz in HORIZONS},
        "auc_big_by_horizon": {hz: float(np.mean([x["auc_mean"] for x in wf if x.get("target") == "big" and x.get("horizon") == hz] or [np.nan])) for hz in HORIZONS},
    }
    print("\nRESUMEN:", json.dumps(summary, indent=1, default=str))
    if a.out:
        Path(a.out).write_text(json.dumps({"meta": meta, "summary": summary, "univariate": uni, "walk_forward": wf, "economic": econ}, indent=1, default=str))


if __name__ == "__main__":
    main()

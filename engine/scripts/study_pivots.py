"""
Detección de pisos y techos como evento — preregistrado en claude/pivot-detection-20261203.md.

Etiqueta pivotes zigzag (15 %) en diario, construye observables acumulados solo con el pasado,
entrena gradient boosting walk-forward anual y mide AUC, precisión en el decil superior y el adelanto
respecto del cruce EMA20/50 (detector actual).

Uso: python scripts/study_pivots.py --data-dir <dir con SYMBOL_1d.pkl> [--out res.json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

ZZ = 0.15
LOOK = 10


def zigzag_pivots(c: np.ndarray, r: float) -> list[tuple[int, str]]:
    piv, trend, ext = [], 0, 0
    for i in range(1, len(c)):
        if trend >= 0 and c[i] < c[ext] * (1 - r):
            piv.append((ext, "H")); trend, ext = -1, i
        elif trend <= 0 and c[i] > c[ext] * (1 + r):
            piv.append((ext, "L")); trend, ext = 1, i
        elif trend == 0:
            ext = i if c[i] > c[ext] else ext
        elif (trend > 0 and c[i] > c[ext]) or (trend < 0 and c[i] < c[ext]):
            ext = i
    return piv


def features(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"].replace(0, np.nan)
    F = pd.DataFrame(index=df.index)
    ath = c.cummax()
    F["dd_ath"] = c / ath - 1
    F["dd_90"] = c / c.rolling(90).max() - 1
    F["up_90"] = c / c.rolling(90).min() - 1
    idx = np.arange(len(c))
    last_ath_idx = pd.Series(np.where(c.to_numpy() >= ath.to_numpy(), idx, np.nan), index=c.index).ffill()
    F["days_since_ath"] = idx - last_ath_idx.to_numpy()
    for k in (7, 30, 90):
        F[f"ret_{k}"] = c / c.shift(k) - 1
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    F["rsi14"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    lr = np.log(c).diff()
    F["vol30_365"] = lr.rolling(30).std() / lr.rolling(365).std()
    F["volu30_365"] = v.rolling(30).mean() / v.rolling(365).mean()
    F["volu5_30"] = v.rolling(5).mean() / v.rolling(30).mean()
    e50, e200 = c.ewm(span=50, adjust=False).mean(), c.ewm(span=200, adjust=False).mean()
    F["dist_e50"] = c / e50 - 1
    F["dist_e200"] = c / e200 - 1
    F["below_e50_60"] = (c < e50).rolling(60).mean()
    red = (c < c.shift(1)).astype(int)
    streak = red.groupby((red != red.shift()).cumsum()).cumsum() * red
    F["red_streak"] = streak
    green = (c > c.shift(1)).astype(int)
    F["green_streak"] = green.groupby((green != green.shift()).cumsum()).cumsum() * green
    F["range5_30"] = (h - l).rolling(5).mean() / (h - l).rolling(30).mean()
    F["new_low30"] = (c <= c.rolling(30).min()).astype(int)
    F["new_high30"] = (c >= c.rolling(30).max()).astype(int)
    return F


def labels(df: pd.DataFrame) -> pd.DataFrame:
    c = df["Close"].to_numpy()
    piv = zigzag_pivots(c, ZZ)
    n = len(c)
    L = pd.DataFrame(index=df.index)
    low_idx = [i for i, t in piv if t == "L"]
    high_idx = [i for i, t in piv if t == "H"]
    for name, pidx in (("low", low_idx), ("high", high_idx)):
        ahead = np.zeros(n, dtype=int)   # pivote en los próximos LOOK días (t anterior al pivote)
        behind = np.zeros(n, dtype=int)  # pivote en los últimos LOOK días (t posterior o igual)
        for p in pidx:
            ahead[max(0, p - LOOK):p] = 1
            behind[p:min(n, p + LOOK + 1)] = 1
        L[f"{name}_ahead"] = ahead
        L[f"{name}_behind"] = behind
    # cruce EMA20/50 como detector tardío de referencia
    e20, e50 = df["Close"].ewm(span=20, adjust=False).mean(), df["Close"].ewm(span=50, adjust=False).mean()
    L["ema_bull"] = (e20 > e50).astype(int)
    L["ema_cross_up"] = ((L["ema_bull"] == 1) & (L["ema_bull"].shift(1) == 0)).astype(int)
    L["ema_cross_dn"] = ((L["ema_bull"] == 0) & (L["ema_bull"].shift(1) == 1)).astype(int)
    # para B: piso reciente aún no confirmado por el cruce
    L["low_behind_unconfirmed"] = ((L["low_behind"] == 1) & (L["ema_bull"] == 0)).astype(int)
    L["high_behind_unconfirmed"] = ((L["high_behind"] == 1) & (L["ema_bull"] == 1)).astype(int)
    L["pivot_low_day"] = 0
    L.iloc[low_idx, L.columns.get_loc("pivot_low_day")] = 1
    L["pivot_high_day"] = 0
    L.iloc[high_idx, L.columns.get_loc("pivot_high_day")] = 1
    return L


def walk_forward_purged(X: pd.DataFrame, y: pd.Series, n_splits: int = 5, embargo_pct: float = 0.02) -> dict:
    """Walk-forward con purged cross-validation (elimina filtración temporal)."""
    from purgedcv import PurgedWalkForwardCV
    from sklearn.model_selection import cross_val_predict

    mask = X.notna().all(axis=1) & y.notna()
    Xm, ym = X[mask], y[mask]
    if len(Xm) < 500 or ym.nunique() < 2:
        return {"purged_auc_mean": np.nan, "purged_n_splits": 0, "purged_pbo": np.nan}

    cv = PurgedWalkForwardCV(n_splits=n_splits, embargo_pct=embargo_pct)
    clf = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=2.0, min_samples_leaf=40)

    aucs = []
    probs = np.full(len(Xm), np.nan)
    for train_idx, test_idx in cv.split(Xm):
        Xtr, ytr = Xm.iloc[train_idx], ym.iloc[train_idx]
        Xte, yte = Xm.iloc[test_idx], ym.iloc[test_idx]
        if ytr.nunique() < 2 or yte.nunique() < 2:
            continue
        clf.fit(Xtr, ytr)
        p = clf.predict_proba(Xte)[:, 1]
        probs[test_idx] = p
        aucs.append(float(roc_auc_score(yte, p)))

    return {
        "purged_auc_mean": float(np.mean(aucs)) if aucs else np.nan,
        "purged_auc_std": float(np.std(aucs)) if aucs else np.nan,
        "purged_n_splits": len(aucs),
        "purged_aucs": aucs,
        "purged_probs": pd.Series(probs, index=Xm.index),
    }


def walk_forward(X: pd.DataFrame, y: pd.Series, years: pd.Series, group: pd.Series) -> dict:
    res, probs = [], pd.Series(np.nan, index=X.index)
    for yr in sorted(years.unique()):
        if yr < 2018:
            continue
        tr, te = years < yr, years == yr
        m_tr = tr & X.notna().all(axis=1) & y.notna()
        m_te = te & X.notna().all(axis=1) & y.notna()
        if m_tr.sum() < 500 or m_te.sum() < 100 or y[m_te].nunique() < 2 or y[m_tr].nunique() < 2:
            continue
        clf = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=2.0, min_samples_leaf=40)
        clf.fit(X[m_tr], y[m_tr])
        p = clf.predict_proba(X[m_te])[:, 1]
        probs[m_te] = p
        auc = roc_auc_score(y[m_te], p)
        thr = np.quantile(p, 0.9)
        top = p >= thr
        res.append({"year": int(yr), "auc": float(auc), "n": int(m_te.sum()), "base_rate": float(y[m_te].mean()),
                    "precision_top10": float(y[m_te][top].mean()), "lift_top10": float(y[m_te][top].mean() / max(y[m_te].mean(), 1e-9))})
    return {"by_year": res, "auc_mean": float(np.mean([r["auc"] for r in res])) if res else np.nan,
            "years_above_065": int(sum(1 for r in res if r["auc"] > 0.65)), "years": len(res), "probs": probs}


def lead_vs_ema(all_: pd.DataFrame, probs: np.ndarray, thr_q: float = 0.9) -> dict:
    """Para cada piso real: primer día con alerta (prob ≥ umbral) dentro de ±LOOK, vs el cruce EMA20/50 posterior."""
    leads, caught, false_alerts, total_alerts = [], 0, 0, 0
    df = all_.assign(_p=probs)
    for sym, g in df.groupby("symbol", sort=False):
        p = g["_p"].to_numpy()
        if np.isfinite(p).sum() < 100:
            continue
        thr = np.nanquantile(p, thr_q)
        alert = np.nan_to_num(p, nan=-1) >= thr
        c = g["Close"].to_numpy()
        piv_low = np.nonzero(g["pivot_low_day"].to_numpy())[0]
        cross = np.nonzero(g["ema_cross_up"].to_numpy())[0]
        total_alerts += int(alert.sum())
        used = np.zeros(len(g), dtype=bool)
        for pl in piv_low:
            win = range(max(0, pl - LOOK), min(len(g), pl + LOOK + 1))
            a_days = [i for i in win if alert[i]]
            nxt_cross = [k for k in cross if k >= pl]
            if a_days and nxt_cross:
                a, k = a_days[0], nxt_cross[0]
                leads.append({"symbol": sym, "lead_days": int(k - a), "price_adv_pct": float((c[k] / c[a] - 1) * 100), "alert_vs_pivot_days": int(a - pl)})
                caught += 1
            for i in win:
                used[i] = True
        false_alerts += int((alert & ~used).sum())
    ld = [x["lead_days"] for x in leads]
    pa = [x["price_adv_pct"] for x in leads]
    return {"pivots_caught": caught, "pivots_total": int(df["pivot_low_day"].sum()),
            "lead_days_median": float(np.median(ld)) if ld else None,
            "price_advantage_pct_median": float(np.median(pa)) if pa else None,
            "alert_vs_pivot_days_median": float(np.median([x["alert_vs_pivot_days"] for x in leads])) if leads else None,
            "alerts_total": total_alerts, "alerts_outside_pivot_window": false_alerts}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--symbols", default="BTC-USD,ETH-USD,SOL-USD,XRP-USD,DOGE-USD,BNB-USD")
    ap.add_argument("--group", default="crypto", help="etiqueta del grupo para el reporte")
    ap.add_argument("--out", default="")
    ap.add_argument("--purged", action="store_true", help="Usar purged walk-forward CV además del anual")
    a = ap.parse_args()
    frames, feat_cols = [], None
    for sym in a.symbols.split(","):
        p = Path(a.data_dir) / f"{sym}_1d.pkl"
        if not p.exists():
            print("falta", sym); continue
        df = pd.read_pickle(p)
        F, L = features(df), labels(df)
        feat_cols = list(F.columns)
        g = pd.concat([df[["Close"]], F, L], axis=1)
        g["symbol"] = sym
        frames.append(g)
        print(f"{sym}: {len(df)} días, pisos={int(L['pivot_low_day'].sum())}, techos={int(L['pivot_high_day'].sum())}")
    all_ = pd.concat(frames)
    all_["year"] = all_.index.year
    all_ = all_.reset_index().rename(columns={"index": "date", "Date": "date"}).set_index(pd.RangeIndex(len(all_)))
    all_ = all_.sort_values(["symbol", "date"]).reset_index(drop=True)
    X = all_[feat_cols]
    out = {"group": a.group, "n_rows": int(len(all_)), "pivots_low": int(all_["pivot_low_day"].sum()), "pivots_high": int(all_["pivot_high_day"].sum())}
    for name, ycol in (("A_low_ahead", "low_ahead"), ("B_low_behind_unconfirmed", "low_behind_unconfirmed"),
                       ("A_high_ahead", "high_ahead"), ("B_high_behind_unconfirmed", "high_behind_unconfirmed")):
        r = walk_forward(X, all_[ycol], all_["year"], all_["symbol"])
        probs = r.pop("probs")
        if name.startswith("A_low") or name.startswith("B_low"):
            r["lead_vs_ema"] = lead_vs_ema(all_, probs.to_numpy())
        # Purged cross-validation: valida que el AUC no sea overfitting
        if a.purged:
            pcv = walk_forward_purged(X, all_[ycol])
            r["purged_cv"] = {k: v for k, v in pcv.items() if k != "purged_probs"}
            print(f"\n== {name}: AUC anual {r['auc_mean']:.3f} · PURGED AUC {pcv['purged_auc_mean']:.3f} ± {pcv.get('purged_auc_std', 0):.3f} ({pcv['purged_n_splits']} splits)")
            if abs(r['auc_mean'] - pcv['purged_auc_mean']) > 0.05:
                print(f"   ⚠️  DIFERENCIA {r['auc_mean'] - pcv['purged_auc_mean']:+.3f} entre anual y purged — posible overfitting")
        else:
            print(f"\n== {name}: AUC medio {r['auc_mean']:.3f} · años con AUC>0.65: {r['years_above_065']}/{r['years']}")
        out[name] = r
        for yrow in r["by_year"]:
            print(f"   {yrow['year']}: AUC {yrow['auc']:.3f}  base {yrow['base_rate']:.2f}  prec@top10 {yrow['precision_top10']:.2f}  lift {yrow['lift_top10']:.2f}")
        if "lead_vs_ema" in r:
            print("   vs cruce EMA20/50:", r["lead_vs_ema"])
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()

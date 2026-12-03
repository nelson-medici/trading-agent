"""
Estudio de anticipación: ¿qué se puede saber ANTES de un movimiento grande?

Pregunta 1 (cuándo):   ¿se puede anticipar que viene un movimiento grande, sin importar el sentido?
Pregunta 2 (hacia dónde): ¿se puede anticipar el sentido?

Método
  - Velas de 1h de Binance, 2 años, 14 activos. Los marcos mayores (4h, día, semana, mes) se
    construyen con ventanas móviles sobre la misma serie, usando solo información pasada.
  - En cada hora se calculan ~35 observables de arriba hacia abajo (posición en el rango de
    90/30/7 días, tendencia, compresión de volatilidad, volumen, momentum, BTC, amplitud).
  - Objetivo: retorno futuro a 4h / 24h / 72h medido en unidades de volatilidad propia (z),
    y etiqueta de triple barrera (toca +1.5σ antes que −1.5σ dentro del horizonte).
  - Evidencia univariada: correlación de rangos (IC) en muestras NO solapadas, por separado en
    la primera y la segunda mitad. Un observable cuenta solo si mantiene signo en las dos.
  - Evidencia multivariada: gradient boosting entrenado hacia adelante (walk-forward) con
    purga entre entrenamiento y prueba. Se reporta AUC y resultado económico neto de comisión
    SOLO sobre datos que el modelo no vio.

Uso (desde engine/):  poetry run python scripts/study_anticipation.py --days 730
"""
import argparse, sys, warnings
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backtest_scalper import fetch  # noqa: E402

warnings.filterwarnings("ignore")
SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT", "LINK/USDT",
        "SUI/USDT", "NEAR/USDT", "HYPE/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT"]
FEE_RT = 0.002          # ida y vuelta
D, W, M, Q = 24, 168, 720, 2160   # horas en día, semana, mes, trimestre
HORIZONS = [4, 24, 72]
BARRIER = 1.5           # en desvíos del horizonte


def rsi(close: pd.Series, n: int) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def pos_in_range(c, h, l, n):
    hi, lo = h.rolling(n).max(), l.rolling(n).min()
    return (c - lo) / (hi - lo).replace(0, np.nan)


def features(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l, v = df["close"], df["high"], df["low"], df["volume"]
    lc = np.log(c)
    r = lc.diff()
    f = pd.DataFrame(index=df.index)
    # ── Contexto largo (semanas / meses) ──
    f["pos_90d"] = pos_in_range(c, h, l, Q)
    f["pos_30d"] = pos_in_range(c, h, l, M)
    f["pos_7d"] = pos_in_range(c, h, l, W)
    f["dd_90d"] = c / h.rolling(Q).max() - 1
    f["dist_sma_50d"] = c / c.rolling(50 * D).mean() - 1
    f["dist_sma_20d"] = c / c.rolling(20 * D).mean() - 1
    f["ret_30d"] = lc.diff(M)
    f["ret_7d"] = lc.diff(W)
    # ── Marco medio (días / 4h) ──
    f["ret_72h"] = lc.diff(72)
    f["ret_24h"] = lc.diff(D)
    f["ret_4h"] = lc.diff(4)
    f["ret_1h"] = r
    f["rsi_1d"] = rsi(c, 14 * D)
    f["rsi_4h"] = rsi(c, 14 * 4)
    f["rsi_1h"] = rsi(c, 14)
    # ── Volatilidad y compresión ──
    vol_d, vol_w, vol_m, vol_q = (r.rolling(n).std() for n in (D, W, M, Q))
    f["vol_30d"] = vol_m
    f["vol_ratio_24h_30d"] = vol_d / vol_m          # < 1 = comprimido
    f["vol_ratio_7d_90d"] = vol_w / vol_q
    bbw = c.rolling(80).std() / c.rolling(80).mean()   # ancho de bandas en 4h (20 velas de 4h)
    f["bbw_pct_30d"] = bbw.rolling(M).rank(pct=True)   # percentil del ancho: bajo = squeeze
    rng_d = (h.rolling(D).max() - l.rolling(D).min()) / c
    f["range_24h_vs_14d"] = rng_d / rng_d.rolling(14 * D).mean()
    f["range_7d_pct_90d"] = ((h.rolling(W).max() - l.rolling(W).min()) / c).rolling(Q).rank(pct=True)
    # ── Volumen ──
    v_d, v_w = v.rolling(D).sum(), v.rolling(W).sum()
    f["vol_z_24h"] = np.log(v_d / (v.rolling(M).sum() / 30)).replace([np.inf, -np.inf], np.nan)
    f["vol_trend_7d_30d"] = np.log(v_w / (v.rolling(M).sum() * 7 / 30)).replace([np.inf, -np.inf], np.nan)
    up = v.where(r > 0, 0.0)
    f["upvol_share_24h"] = up.rolling(D).sum() / v_d.replace(0, np.nan)
    f["upvol_share_7d"] = up.rolling(W).sum() / v_w.replace(0, np.nan)
    # divergencia precio-volumen: el precio sube pero el volumen alcista cae (y al revés)
    f["pv_div_7d"] = np.sign(f["ret_7d"]) * (f["upvol_share_7d"] - 0.5) * -1
    # ── Estructura de vela (última hora y último día) ──
    body = (c - df["open"]).abs()
    f["wick_ratio_1h"] = ((h - l) - body) / (h - l).replace(0, np.nan)
    f["close_loc_24h"] = (c - l.rolling(D).min()) / (h.rolling(D).max() - l.rolling(D).min()).replace(0, np.nan)
    f["hour"] = df.index.hour
    f["dow"] = df.index.dayofweek
    return f


def triple_barrier(c: np.ndarray, h: np.ndarray, l: np.ndarray, sig: np.ndarray, H: int) -> np.ndarray:
    """+1 si toca +BARRIER·σ·√H antes que −BARRIER·σ·√H dentro de H horas; −1 al revés; 0 si ninguna."""
    n = len(c)
    out = np.zeros(n)
    width = BARRIER * sig * np.sqrt(H)
    upb, dnb = c * np.exp(width), c * np.exp(-width)
    done = np.zeros(n, dtype=bool)
    for k in range(1, H + 1):
        hh = np.full(n, np.nan); ll = np.full(n, np.nan)
        hh[:-k], ll[:-k] = h[k:], l[k:]
        hit_dn = (~done) & (ll <= dnb)       # conservador: si toca las dos en la misma vela, cuenta abajo
        hit_up = (~done) & (hh >= upb) & ~hit_dn
        out[hit_dn], out[hit_up] = -1, 1
        done |= hit_dn | hit_up
    out[-H:] = np.nan
    out[np.isnan(width)] = np.nan
    return out


def build(days: int, cache: Path) -> pd.DataFrame:
    raw = {}
    for s in SYMS:
        df = fetch(s, "1h", days, cache)
        if len(df) < Q + 500:
            print(f"  {s}: historia insuficiente ({len(df)} velas), se omite")
            continue
        df = df.assign(ts=pd.to_datetime(df["ts"], utc=True)).set_index("ts")
        raw[s] = df[~df.index.duplicated()]
    close = pd.DataFrame({s: d["close"] for s, d in raw.items()})
    btc = features(raw["BTC/USDT"])
    breadth = (close > close.rolling(20 * D).mean()).where(close.notna()).mean(axis=1)   # amplitud del mercado
    xs_ret7 = np.log(close).diff(W)
    frames = []
    for s, df in raw.items():
        f = features(df)
        for col in ("ret_1h", "ret_4h", "ret_24h", "ret_7d", "vol_ratio_24h_30d", "bbw_pct_30d", "pos_30d"):
            f[f"btc_{col}"] = btc[col].reindex(f.index)
        f["rs_vs_btc_7d"] = f["ret_7d"] - f["btc_ret_7d"]
        f["breadth_20d"] = breadth.reindex(f.index)
        f["xs_rank_7d"] = xs_ret7.rank(axis=1, pct=True)[s].reindex(f.index)   # fuerza relativa en el universo
        lc = np.log(df["close"])
        sig = f["vol_30d"]
        for H in HORIZONS:
            fwd = lc.shift(-H) - lc
            f[f"fwd_{H}"] = fwd
            f[f"z_{H}"] = fwd / (sig * np.sqrt(H))
            f[f"tb_{H}"] = triple_barrier(df["close"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy(),
                                          sig.to_numpy(), H)
            # mayor excursión absoluta dentro del horizonte, en σ: mide "hubo movimiento grande"
            fh = df["high"][::-1].rolling(H).max()[::-1].shift(-1)
            fl = df["low"][::-1].rolling(H).min()[::-1].shift(-1)
            f[f"exc_{H}"] = np.maximum(np.log(fh / df["close"]), np.log(df["close"] / fl)) / (sig * np.sqrt(H))
        f["symbol"] = s
        frames.append(f)
    return pd.concat(frames).sort_index()


def ic_table(data: pd.DataFrame, feats: list[str], H: int) -> pd.DataFrame:
    """IC de rangos sobre muestras no solapadas (una cada H horas), por mitades."""
    d = data[data.index.hour % max(H, 1) == 0] if H < 24 else data[(data.index.hour == 0) & (data.index.dayofyear % (H // 24) == 0)]
    mid = d.index[0] + (d.index[-1] - d.index[0]) / 2
    rows = []
    for ft in feats:
        row = {"observable": ft}
        for tgt, name in ((f"z_{H}", "dir"), (f"exc_{H}", "mag")):
            for half, part in (("1", d[d.index < mid]), ("2", d[d.index >= mid])):
                x = part[[ft, tgt]].dropna()
                row[f"{name}_{half}"] = spearmanr(x[ft], x[tgt]).statistic if len(x) > 200 else np.nan
        row["n"] = len(d[[ft, f"z_{H}"]].dropna())
        rows.append(row)
    t = pd.DataFrame(rows).set_index("observable")
    for name in ("dir", "mag"):
        t[f"{name}_estable"] = (np.sign(t[f"{name}_1"]) == np.sign(t[f"{name}_2"])) & (t[[f"{name}_1", f"{name}_2"]].abs().min(axis=1) >= 0.03)
    return t


def walk_forward(data: pd.DataFrame, feats: list[str], H: int, target: str, n_folds: int = 6):
    """Entrena con todo lo anterior a cada bloque de prueba (dejando H+1 horas de purga) y predice el bloque."""
    d = data.dropna(subset=[target])
    times = d.index.unique().sort_values()
    start = times[int(len(times) * 0.4)]                    # primer 40% solo para entrenar
    edges = pd.date_range(start, times[-1], periods=n_folds + 1)
    preds = []
    for a, b in zip(edges[:-1], edges[1:]):
        train = d[d.index < a - pd.Timedelta(hours=H + 1)]
        test = d[(d.index >= a) & (d.index < b)]
        if len(train) < 5000 or len(test) < 500 or train[target].nunique() < 2:
            continue
        m = HistGradientBoostingClassifier(max_depth=4, learning_rate=0.05, max_iter=200, min_samples_leaf=200,
                                           l2_regularization=1.0, random_state=0)
        m.fit(train[feats], train[target])
        preds.append(pd.DataFrame({"p": m.predict_proba(test[feats])[:, 1], "y": test[target].to_numpy(),
                                   "fwd": test[f"fwd_{H}"].to_numpy(), "tb": test[f"tb_{H}"].to_numpy(),
                                   "symbol": test["symbol"].to_numpy()}, index=test.index))
    return pd.concat(preds) if preds else pd.DataFrame()


def econ(p: pd.DataFrame, H: int, q: float, side: int) -> dict:
    """Operar solo el cuantil más confiado, una entrada cada H horas por activo (sin solapar), neto de comisión."""
    thr = p["p"].quantile(q) if side > 0 else p["p"].quantile(1 - q)
    sel = p[p["p"] >= thr] if side > 0 else p[p["p"] <= thr]
    sel = sel[sel.index.hour % H == 0] if H < 24 else sel[sel.index.hour == 0]
    if H > 24:
        sel = sel[sel.index.dayofyear % (H // 24) == 0]
    if len(sel) < 30:
        return {"trades": len(sel)}
    net = side * sel["fwd"] - FEE_RT
    return {"trades": len(sel), "acierto_%": (side * sel["fwd"] > 0).mean() * 100, "bruto_%": (side * sel["fwd"]).mean() * 100,
            "neto_%": net.mean() * 100, "t": net.mean() / (net.std() / np.sqrt(len(net)))}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=730)
    ap.add_argument("--cache", default=".bt_cache")
    ap.add_argument("--out", default="anticipation")
    a = ap.parse_args()
    cache = Path(a.cache); cache.mkdir(exist_ok=True)
    pd.set_option("display.width", 220); pd.set_option("display.max_rows", 100); pd.set_option("display.max_columns", 30)

    data = build(a.days, cache)
    targets = [c for c in data.columns if c.split("_")[0] in ("fwd", "z", "tb", "exc")]
    feats = [c for c in data.columns if c not in targets + ["symbol"]]
    data = data.dropna(subset=["pos_90d", "vol_ratio_7d_90d"])
    print(f"\n{len(data):,} observaciones horarias · {data['symbol'].nunique()} activos · {data.index[0]:%Y-%m-%d} → {data.index[-1]:%Y-%m-%d} · {len(feats)} observables\n")

    for H in HORIZONS:
        big = (data[f"exc_{H}"] >= BARRIER)
        tb = data[f"tb_{H}"]
        print(f"=== Horizonte {H}h ===")
        print(f"Tasas base: movimiento ≥{BARRIER}σ en {big.mean()*100:.1f}% de las horas · barrera arriba {(tb==1).mean()*100:.1f}% · abajo {(tb==-1).mean()*100:.1f}% · ninguna {(tb==0).mean()*100:.1f}%")
        t = ic_table(data, [f for f in feats if f not in ("hour", "dow")], H)
        t.round(3).to_csv(f"{a.out}_ic_{H}h.csv")
        show = t[(t["dir_estable"]) | (t["mag_estable"])].copy()
        show["|dir|"] = show[["dir_1", "dir_2"]].abs().min(axis=1).where(show["dir_estable"], 0)
        show["|mag|"] = show[["mag_1", "mag_2"]].abs().min(axis=1).where(show["mag_estable"], 0)
        print("\nObservables con señal estable en las dos mitades (IC de rangos; dir = sentido, mag = tamaño):")
        print(show.sort_values(["|mag|", "|dir|"], ascending=False)[["dir_1", "dir_2", "dir_estable", "mag_1", "mag_2", "mag_estable", "n"]].round(3).to_string())

        # ── Modelo combinado, solo fuera de muestra ──
        d = data.copy()
        d["y_big"] = (d[f"exc_{H}"] >= BARRIER).astype(float).where(d[f"exc_{H}"].notna())
        p_big = walk_forward(d, feats, H, "y_big")
        d_dir = d[d[f"tb_{H}"].isin([1, -1])].copy()         # sentido, condicionado a que hubo movimiento
        d_dir["y_up"] = (d_dir[f"tb_{H}"] == 1).astype(float)
        p_dir = walk_forward(d_dir, feats, H, "y_up")
        d["y_ret"] = (d[f"fwd_{H}"] > 0).astype(float).where(d[f"fwd_{H}"].notna())
        p_ret = walk_forward(d, feats, H, "y_ret")
        print(f"\nModelo combinado fuera de muestra (AUC: 0.50 = azar, 1.00 = perfecto):")
        print(f"  ¿Viene un movimiento grande?       AUC {roc_auc_score(p_big['y'], p_big['p']):.3f}   (n={len(p_big):,})")
        print(f"  ¿Hacia dónde, si hay movimiento?   AUC {roc_auc_score(p_dir['y'], p_dir['p']):.3f}   (n={len(p_dir):,})")
        print(f"  ¿Sube o baja en {H}h?               AUC {roc_auc_score(p_ret['y'], p_ret['p']):.3f}   (n={len(p_ret):,})")
        # calibración de la pregunta "cuándo": tasa real de movimiento grande por decil de probabilidad
        dec = p_big.groupby(pd.qcut(p_big["p"], 10, labels=False, duplicates="drop"))["y"].mean() * 100
        print("  Tasa real de movimiento grande por decil de probabilidad predicha (1 = menos probable):")
        print("   " + "  ".join(f"{int(k)+1}:{val:.0f}%" for k, val in dec.items()))
        print("  Resultado de operar solo la señal más confiada del modelo de sentido (neto de 0,2%):")
        for q in (0.9, 0.97):
            for side, nm in ((1, "long "), (-1, "short")):
                e = econ(p_ret, H, q, side)
                if "neto_%" in e:
                    print(f"   top {round((1-q)*100)}% {nm}: {e['trades']:>5} trades · acierto {e['acierto_%']:.1f}% · bruto {e['bruto_%']:+.2f}% · neto {e['neto_%']:+.2f}% · t={e['t']:+.1f}")
        p_big.to_csv(f"{a.out}_pbig_{H}h.csv"); p_ret.to_csv(f"{a.out}_pret_{H}h.csv"); p_dir.to_csv(f"{a.out}_pdir_{H}h.csv")
        print()

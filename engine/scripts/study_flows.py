"""
Estudio de anticipación, parte 2: ¿aporta dirección la información de FLUJO y de DERIVADOS?

El precio y el volumen por sí solos anticipan el tamaño del movimiento pero no el sentido
(ver study_anticipation.py). Acá se agregan observables que miden quién empuja y quién está
apalancado, todos de datos públicos de Binance:
  - Flujo spot: volumen comprador agresivo (taker buy) y tamaño medio de operación.
  - Futuros: funding, interés abierto, ratio long/short de cuentas y de grandes traders,
    ratio de volumen taker comprador/vendedor.
Se compara el mismo modelo walk-forward con y sin estos observables, solo fuera de muestra.

Uso (desde engine/):  poetry run python scripts/study_flows.py --days 730
"""
import argparse, io, json, sys, time, urllib.request, warnings, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_anticipation as base  # noqa: E402

warnings.filterwarnings("ignore")
D, W, M, Q = base.D, base.W, base.M, base.Q
BULK = "https://data.binance.vision/data/futures/um"
HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]


def fetch_flow(symbol: str, days: int, cache: Path) -> pd.DataFrame:
    """Velas 1h con volumen taker comprador y cantidad de operaciones."""
    f = cache / f"{symbol.replace('/', '')}_1hflow_{days}d.csv"
    if f.exists():
        return pd.read_csv(f, parse_dates=["ts"])
    end = int(time.time() * 1000); cur = end - days * 86_400_000; rows = []; host = None
    while cur < end:
        data = None
        for h in ([host] if host else HOSTS):
            try:
                with urllib.request.urlopen(f"{h}/api/v3/klines?symbol={symbol.replace('/', '')}&interval=1h&startTime={cur}&limit=1000", timeout=20) as r:
                    data = json.loads(r.read()); host = h; break
            except Exception:
                continue
        if not data:
            break
        rows += data; cur = data[-1][0] + 1
        if len(data) < 1000:
            break
    df = pd.DataFrame([{"ts": pd.Timestamp(k[0], unit="ms", tz="UTC"), "close": float(k[4]), "volume": float(k[5]),
                        "trades": int(k[8]), "taker_buy": float(k[9])} for k in rows])
    df.to_csv(f, index=False)
    return df


def _get_zip_csv(url: str, dest: Path) -> pd.DataFrame | None:
    """Descarga un zip del archivo público de Binance y devuelve su CSV. Guarda un marcador si no existe."""
    if dest.exists():
        return pd.read_csv(dest) if dest.stat().st_size > 0 else None
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
        df = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])))
        df.to_csv(dest, index=False)
        return df
    except Exception:
        dest.write_text("")
        return None


def fetch_derivs(symbol: str, start: pd.Timestamp, end: pd.Timestamp, cache: Path) -> pd.DataFrame:
    sym = symbol.replace("/", "")
    d = cache / "deriv" / sym; d.mkdir(parents=True, exist_ok=True)
    months = pd.period_range(start.tz_localize(None), end.tz_localize(None), freq="M")
    days = pd.date_range(start.normalize(), end.normalize() - pd.Timedelta(days=1), freq="D")
    jobs = [(f"{BULK}/monthly/fundingRate/{sym}/{sym}-fundingRate-{m}.zip", d / f"fund-{m}.csv") for m in months]
    jobs += [(f"{BULK}/daily/metrics/{sym}/{sym}-metrics-{x:%Y-%m-%d}.zip", d / f"met-{x:%Y-%m-%d}.csv") for x in days]
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda j: _get_zip_csv(*j), jobs))
    fund = [r for r, j in zip(res, jobs) if r is not None and "fund-" in j[1].name]
    met = [r for r, j in zip(res, jobs) if r is not None and "met-" in j[1].name]
    out = pd.DataFrame(index=pd.date_range(start.floor("h"), end.ceil("h"), freq="h", tz="UTC"))
    if fund:
        fr = pd.concat(fund)
        fr.index = pd.to_datetime(fr["calc_time"], unit="ms", utc=True).dt.floor("h")
        out["funding"] = fr["last_funding_rate"].astype(float)[~fr.index.duplicated()].reindex(out.index).ffill(limit=12)
    if met:
        mt = pd.concat(met)
        mt.index = pd.to_datetime(mt["create_time"], utc=True)
        mt = mt[~mt.index.duplicated()].sort_index()
        cols = {"sum_open_interest": "oi", "count_toptrader_long_short_ratio": "ls_top_acc", "sum_toptrader_long_short_ratio": "ls_top_pos",
                "count_long_short_ratio": "ls_all", "sum_taker_long_short_vol_ratio": "taker_ls"}
        hourly = mt[list(cols)].apply(pd.to_numeric, errors="coerce").rename(columns=cols)
        last = hourly[["oi", "ls_top_acc", "ls_top_pos", "ls_all"]].resample("1h", label="right", closed="right").last()
        tk = np.log(hourly["taker_ls"].replace(0, np.nan)).resample("1h", label="right", closed="right").mean()
        out = out.join(last).join(tk.rename("taker_ls_log"))
        out[["oi", "ls_top_acc", "ls_top_pos", "ls_all"]] = out[["oi", "ls_top_acc", "ls_top_pos", "ls_all"]].ffill(limit=3)
    return out


def flow_features(fl: pd.DataFrame, dv: pd.DataFrame) -> pd.DataFrame:
    fl = fl.assign(ts=pd.to_datetime(fl["ts"], utc=True)).set_index("ts"); fl = fl[~fl.index.duplicated()]
    v, tb, n = fl["volume"], fl["taker_buy"], fl["trades"]
    f = pd.DataFrame(index=fl.index)
    for name, w in (("1h", 1), ("4h", 4), ("24h", D), ("7d", W)):
        f[f"tbr_{name}"] = tb.rolling(w).sum() / v.rolling(w).sum().replace(0, np.nan) - 0.5   # >0 = compradores agresivos dominan
    f["tbr_24h_z"] = (f["tbr_24h"] - f["tbr_24h"].rolling(M).mean()) / f["tbr_24h"].rolling(M).std()
    f["cvd_7d_norm"] = (2 * tb - v).rolling(W).sum() / v.rolling(M).sum().replace(0, np.nan)
    size = v / n.replace(0, np.nan)
    f["trade_size_24h_z"] = np.log(size.rolling(D).mean() / size.rolling(M).mean())
    # divergencia precio-flujo: el precio subió pero el flujo neto fue vendedor (y al revés)
    f["px_flow_div_24h"] = np.sign(np.log(fl["close"]).diff(D)) * -np.sign(f["tbr_24h"])
    # el índice de las velas es su hora de APERTURA y los observables usan el cierre (una hora después):
    # se toma el dato de derivados vigente a ese cierre, no el de la apertura
    dv = dv.shift(-1).reindex(f.index)
    if "funding" in dv:
        f["funding"] = dv["funding"]
        f["funding_7d"] = dv["funding"].rolling(W).mean()
        f["funding_z_90d"] = (dv["funding"] - dv["funding"].rolling(Q).mean()) / dv["funding"].rolling(Q).std()
    if "oi" in dv:
        loi = np.log(dv["oi"].replace(0, np.nan))
        for name, w in (("4h", 4), ("24h", D), ("7d", W)):
            f[f"oi_chg_{name}"] = loi.diff(w)
        f["oi_z_30d"] = (loi - loi.rolling(M).mean()) / loi.rolling(M).std()
        # precio sube con interés abierto subiendo = entra apalancamiento nuevo; con OI cayendo = cierre de cortos
        f["px_x_oi_24h"] = np.log(fl["close"]).diff(D) * f["oi_chg_24h"] * 1e3
        for col in ("ls_top_acc", "ls_top_pos", "ls_all"):
            s = np.log(dv[col].replace(0, np.nan))
            f[col] = s
            f[f"{col}_chg_24h"] = s.diff(D)
        f["smart_vs_crowd"] = f["ls_top_pos"] - f["ls_all"]        # grandes traders vs cuentas minoristas
        f["taker_ls_24h"] = dv["taker_ls_log"].rolling(D).mean()
        f["taker_ls_4h"] = dv["taker_ls_log"].rolling(4).mean()
    return f


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=730)
    ap.add_argument("--cache", default=".bt_cache")
    ap.add_argument("--out", default="flows")
    a = ap.parse_args()
    cache = Path(a.cache); cache.mkdir(exist_ok=True)
    pd.set_option("display.width", 220); pd.set_option("display.max_rows", 100)

    data = base.build(a.days, cache)
    targets = [c for c in data.columns if c.split("_")[0] in ("fwd", "z", "tb", "exc")]
    base_feats = [c for c in data.columns if c not in targets + ["symbol"]]
    parts = []
    for sym, g in data.groupby("symbol"):
        t0 = time.time()
        fl = fetch_flow(sym, a.days, cache)
        dv = fetch_derivs(sym, g.index[0], g.index[-1], cache)
        ff = flow_features(fl, dv)
        parts.append(g.join(ff.reindex(g.index)))
        print(f"  {sym}: flujo y derivados listos ({time.time() - t0:.0f}s) · cobertura OI {ff.get('oi_chg_24h', pd.Series(dtype=float)).reindex(g.index).notna().mean()*100:.0f}%", flush=True)
    data = pd.concat(parts).sort_index().dropna(subset=["pos_90d", "vol_ratio_7d_90d"])
    new_feats = [c for c in data.columns if c not in targets + ["symbol"] + base_feats]
    print(f"\n{len(data):,} observaciones · {len(base_feats)} observables de precio/volumen + {len(new_feats)} de flujo/derivados\n")

    for H in base.HORIZONS:
        print(f"=== Horizonte {H}h ===")
        t = base.ic_table(data, new_feats, H)
        t.round(3).to_csv(f"{a.out}_ic_{H}h.csv")
        show = t[t["dir_estable"]].copy()
        show["min"] = show[["dir_1", "dir_2"]].abs().min(axis=1)
        print("Observables de flujo/derivados con señal de SENTIDO estable en las dos mitades:")
        print(show.sort_values("min", ascending=False)[["dir_1", "dir_2", "n"]].round(3).to_string() if len(show) else "  ninguno")
        d = data.copy()
        d["y_ret"] = (d[f"fwd_{H}"] > 0).astype(float).where(d[f"fwd_{H}"].notna())
        for label, feats in (("solo precio/volumen", base_feats), ("+ flujo y derivados", base_feats + new_feats), ("solo flujo y derivados", new_feats)):
            p = base.walk_forward(d, feats, H, "y_ret")
            aucs = [roc_auc_score(g["y"], g["p"]) for _, g in p.groupby(p.index.to_period("M")) if g["y"].nunique() == 2 and len(g) > 500]
            s = p[p.index.hour % H == 0] if H < 24 else p[p.index.hour == 0]
            if H > 24:
                s = s[s.index.dayofyear % (H // 24) == 0]
            s = s.assign(rel=s["fwd"] - s.groupby(level=0)["fwd"].transform("mean"), q=pd.qcut(s["p"], 5, labels=False, duplicates="drop"))
            top, bot = s[s["q"] == s["q"].max()], s[s["q"] == 0]
            spread = top["fwd"].mean() - bot["fwd"].mean()
            se = np.sqrt(top["fwd"].var() / len(top) + bot["fwd"].var() / len(bot))
            print(f"  {label:24s} AUC {roc_auc_score(p['y'], p['p']):.3f} · AUC por mes {np.mean(aucs):.3f} ({sum(x > 0.5 for x in aucs)}/{len(aucs)} meses > 0.50)"
                  f" · quintil alto − bajo: {spread*100:+.2f}% (t={spread/se:+.1f}) · relativo al universo: {(top['rel'].mean()-bot['rel'].mean())*100:+.2f}%")
            p.to_csv(f"{a.out}_pret_{H}h_{'base' if feats is base_feats else 'solo_flujo' if feats is new_feats else 'todo'}.csv")
        print()

"""
Estudio de patrones: ¿qué pasa DESPUÉS de cada patrón de velas y de cada figura chartista?

Parte A — 61 patrones de velas japonesas (TA-Lib) en 1h, 4h y 1d.
Parte B — figuras chartistas con los detectores del propio engine (doble techo/piso, HCH,
          banderas, cuñas, triángulos, rupturas, barridos de liquidez, rechazos) en 4h y 1d.

Para cada patrón se mide el retorno posterior EN EL SENTIDO que el patrón predice, en unidades de
volatilidad, y relativo al promedio del universo en ese mismo instante (para no confundir
"el patrón bajista acertó" con "todo el mercado cayó"). Un patrón cuenta como informativo solo si:
  - tiene al menos 100 apariciones,
  - el efecto tiene el mismo signo en la primera y en la segunda mitad del período,
  - y sobrevive a la corrección por comparaciones múltiples (FDR 5%): con cientos de patrones
    probados, varios "funcionan" por puro azar.

Uso (desde engine/):  poetry run python scripts/study_patterns.py --days 730
Requiere: pip install TA-Lib
"""
import argparse, sys, time, warnings
from pathlib import Path
import numpy as np
import pandas as pd
import talib

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backtest_scalper import fetch  # noqa: E402
from src.patterns.detector import detect_all  # noqa: E402

warnings.filterwarnings("ignore")
SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT", "LINK/USDT",
        "SUI/USDT", "NEAR/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT"]
HZ = [1, 3, 6, 12]          # velas hacia adelante
MAIN = 3                    # horizonte principal para el veredicto
FEE_RT = 0.002


def resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    if tf == "1h":
        return df
    rule = {"4h": "4h", "1d": "1D"}[tf]
    o = df.resample(rule, label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return o.dropna()


def add_outcomes(df: pd.DataFrame) -> pd.DataFrame:
    lc = np.log(df["close"])
    sig = lc.diff().rolling(100).std()
    out = pd.DataFrame(index=df.index)
    for k in HZ:
        out[f"fwd_{k}"] = lc.shift(-k) - lc
        out[f"z_{k}"] = out[f"fwd_{k}"] / (sig * np.sqrt(k))
    out["trend_20"] = df["close"] / df["close"].rolling(20).mean() - 1     # contexto: por encima o debajo de su media
    return out


def bh_fdr(p: pd.Series, q: float = 0.05) -> pd.Series:
    """Benjamini-Hochberg: True si el p-valor sobrevive al control de falsos descubrimientos."""
    p = p.dropna().sort_values()
    m = len(p)
    ok = p <= q * (np.arange(1, m + 1) / m)
    k = ok[::-1].idxmax() if ok.any() else None
    passed = pd.Series(False, index=p.index)
    if k is not None:
        passed.loc[: k] = True
    return passed


def summarize(ev: pd.DataFrame, group: list[str]) -> pd.DataFrame:
    """ev: una fila por aparición, con sz_k = z con signo del patrón y rel_k = retorno relativo al universo con signo."""
    mid = ev["ts"].min() + (ev["ts"].max() - ev["ts"].min()) / 2
    rows = []
    for key, g in ev.groupby(group):
        x = g[f"rel_{MAIN}"].dropna()
        if len(x) < 100:
            continue
        h1, h2 = g[g["ts"] < mid][f"rel_{MAIN}"].mean(), g[g["ts"] >= mid][f"rel_{MAIN}"].mean()
        t = x.mean() / (x.std() / np.sqrt(len(x)))
        from scipy.stats import t as tdist
        rows.append({**dict(zip(group, key if isinstance(key, tuple) else (key,))), "n": len(x),
                     "acierta_%": (g[f"sfwd_{MAIN}"] > 0).mean() * 100,
                     "ret_bruto_%": g[f"sfwd_{MAIN}"].mean() * 100,
                     "ret_relativo_%": x.mean() * 100, "t": t, "p": 2 * tdist.sf(abs(t), len(x) - 1),
                     "mitad1_%": h1 * 100, "mitad2_%": h2 * 100, "estable": np.sign(h1) == np.sign(h2)})
    r = pd.DataFrame(rows)
    if len(r):
        r["fdr_5%"] = bh_fdr(r["p"]).reindex(r.index).fillna(False)
        r["informativo"] = r["fdr_5%"] & r["estable"]
    return r


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=730)
    ap.add_argument("--cache", default=".bt_cache")
    ap.add_argument("--out", default="patterns")
    ap.add_argument("--skip-chart", action="store_true")
    a = ap.parse_args()
    cache = Path(a.cache); cache.mkdir(exist_ok=True)
    pd.set_option("display.width", 230); pd.set_option("display.max_rows", 200)

    raw = {}
    for s in SYMS:
        df = fetch(s, "1h", a.days, cache)
        df = df.assign(ts=pd.to_datetime(df["ts"], utc=True)).set_index("ts")
        raw[s] = df[~df.index.duplicated()]

    cdl = talib.get_function_groups()["Pattern Recognition"]
    candle_events, chart_events = [], []
    for tf in ("1h", "4h", "1d"):
        bars = {s: resample(d, tf) for s, d in raw.items()}
        outs = {s: add_outcomes(b) for s, b in bars.items()}
        # retorno medio del universo en cada instante, para medir relativo al mercado
        uni = {k: pd.DataFrame({s: o[f"fwd_{k}"] for s, o in outs.items()}).mean(axis=1) for k in HZ}

        # ── Parte A: velas japonesas ──
        for s, b in bars.items():
            o, h, l, c = (b[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
            oc = outs[s]
            for name in cdl:
                val = getattr(talib, name)(o, h, l, c)
                idx = np.nonzero(val)[0]
                if len(idx) == 0:
                    continue
                e = pd.DataFrame({"ts": b.index[idx], "tf": tf, "symbol": s, "pattern": name[3:], "side": np.sign(val[idx]).astype(int),
                                  "trend_20": oc["trend_20"].to_numpy()[idx]})
                for k in HZ:
                    f = oc[f"fwd_{k}"].to_numpy()[idx]
                    e[f"sfwd_{k}"] = e["side"] * f
                    e[f"rel_{k}"] = e["side"] * (f - uni[k].reindex(b.index).to_numpy()[idx])
                candle_events.append(e)

        # ── Parte B: figuras chartistas (detectores del engine), solo 4h y 1d ──
        if tf == "1h" or a.skip_chart:
            continue
        t0 = time.time()
        for s, b in bars.items():
            bb = b.reset_index()
            oc = outs[s]; seen = set(); n = len(bb); win = 150
            step = 2 if tf == "4h" else 1
            for i in range(win, n - max(HZ) - 1, step):
                w = bb.iloc[i - win + 1: i + 1].reset_index(drop=True)
                try:
                    r = detect_all(w)
                except Exception:
                    continue
                last = len(w) - 1
                found = []
                for d in r.doubles:
                    if d.second_idx >= last - 5:
                        found.append(("double_top" if d.kind == "double_top" else "double_bottom", -1 if d.kind == "double_top" else 1, d.second_ts))
                for x in r.head_shoulders:
                    if x.confirmed:
                        found.append((x.kind, -1 if x.kind == "head_shoulders" else 1, x.head_ts))
                for x in r.flags:
                    if x.confirmed:
                        found.append((x.kind, 1 if x.kind == "bull_flag" else -1, x.pole_end_ts))
                for x in r.wedges:
                    if x.confirmed:
                        found.append((x.kind, -1 if x.kind == "rising_wedge" else 1, x.start_ts))
                for x in r.triangles:
                    if x.breakout in ("up", "down"):
                        found.append((f"triangle_{x.kind}_{x.breakout}", 1 if x.breakout == "up" else -1, x.start_ts))
                for x in r.breakouts:
                    if x.idx >= last - (step - 1):
                        found.append((f"breakout_{x.source}_{x.direction}", 1 if x.direction == "up" else -1, x.ts))
                for x in r.sweeps:
                    if x.idx >= last - (step - 1):
                        found.append((x.kind, 1 if x.kind == "sweep_low" else -1, x.ts))
                for x in r.rejections:
                    if x.idx >= last - (step - 1):
                        found.append((x.kind, 1 if x.kind == "bullish_rejection" else -1, x.ts))
                for name, side, key in found:
                    if (name, key) in seen:
                        continue
                    seen.add((name, key))
                    row = {"ts": b.index[i], "tf": tf, "symbol": s, "pattern": name, "side": side, "trend_20": oc["trend_20"].iloc[i]}
                    for k in HZ:
                        f = oc[f"fwd_{k}"].iloc[i]
                        row[f"sfwd_{k}"] = side * f
                        row[f"rel_{k}"] = side * (f - uni[k].get(b.index[i], np.nan))
                    chart_events.append(row)
            print(f"  figuras {tf} {s}: {len(chart_events)} eventos acumulados ({time.time() - t0:.0f}s)", flush=True)

    ce = pd.concat(candle_events, ignore_index=True)
    ce["lado"] = np.where(ce["side"] > 0, "alcista", "bajista")
    ce.to_csv(f"{a.out}_candle_events.csv", index=False)
    print(f"\n=== PARTE A · Velas japonesas: {len(ce):,} apariciones de {ce['pattern'].nunique()} patrones ===")
    print(f"(retorno a {MAIN} velas en el sentido del patrón; 'relativo' = descontando lo que hizo el mercado en ese momento)\n")
    for tf in ("1h", "4h", "1d"):
        g = ce[ce["tf"] == tf]
        allp = g[f"rel_{MAIN}"].dropna()
        print(f"-- {tf}: todos los patrones juntos: {len(allp):,} apariciones · aciertan sentido {(g[f'sfwd_{MAIN}']>0).mean()*100:.1f}% · "
              f"relativo {allp.mean()*100:+.3f}% (t={allp.mean()/(allp.std()/np.sqrt(len(allp))):+.1f})")
        # con contexto correcto: señal alcista bajo la media de 20 (después de caer), bajista sobre la media
        ctx = g[((g["side"] > 0) & (g["trend_20"] < 0)) | ((g["side"] < 0) & (g["trend_20"] > 0))][f"rel_{MAIN}"].dropna()
        print(f"   solo en contexto de reversión (alcista tras caída / bajista tras suba): {len(ctx):,} · relativo {ctx.mean()*100:+.3f}% (t={ctx.mean()/(ctx.std()/np.sqrt(len(ctx))):+.1f})")
    sa = summarize(ce, ["tf", "pattern", "lado"])
    sa.round(3).to_csv(f"{a.out}_candle_summary.csv", index=False)
    print(f"\nPatrones × marco × sentido con ≥100 apariciones: {len(sa)} · pasan FDR 5%: {int(sa['fdr_5%'].sum())} · informativos (FDR + mismo signo en ambas mitades): {int(sa['informativo'].sum())}")
    print(f"Con t>2 a favor: {int((sa['t']>2).sum())} · con t<-2 (el patrón predice AL REVÉS): {int((sa['t']<-2).sum())} · esperados por azar en cada cola: {len(sa)*0.023:.0f}")
    cols = ["tf", "pattern", "lado", "n", "acierta_%", "ret_bruto_%", "ret_relativo_%", "t", "mitad1_%", "mitad2_%", "fdr_5%", "estable"]
    print("\nLos 12 con efecto más fuerte (en cualquier dirección):")
    print(sa.reindex(sa["t"].abs().sort_values(ascending=False).index)[cols].head(12).round(2).to_string(index=False))

    if chart_events:
        ch = pd.DataFrame(chart_events)
        ch["lado"] = np.where(ch["side"] > 0, "alcista", "bajista")
        ch.to_csv(f"{a.out}_chart_events.csv", index=False)
        print(f"\n=== PARTE B · Figuras chartistas (detectores del engine): {len(ch):,} eventos ===")
        sb = summarize(ch, ["tf", "pattern"])
        sb.round(3).to_csv(f"{a.out}_chart_summary.csv", index=False)
        cnt = ch.groupby(["tf", "pattern"]).size().rename("n").reset_index()
        print("Eventos por figura:\n" + cnt.pivot(index="pattern", columns="tf", values="n").fillna(0).astype(int).to_string())
        if len(sb):
            print(f"\nFiguras con ≥100 eventos: {len(sb)} · informativas (FDR 5% + estables): {int(sb['informativo'].sum())}")
            print(sb.reindex(sb["t"].abs().sort_values(ascending=False).index)[["tf", "pattern", "n", "acierta_%", "ret_bruto_%", "ret_relativo_%", "t", "mitad1_%", "mitad2_%", "fdr_5%", "estable"]].round(2).to_string(index=False))
        # horizonte más largo para figuras (12 velas)
        x = ch.assign(net=ch["sfwd_12"] - FEE_RT)
        print(f"\nTodas las figuras, operadas en su sentido y mantenidas 12 velas: {len(x):,} · aciertan {(x['sfwd_12']>0).mean()*100:.1f}% · bruto {x['sfwd_12'].mean()*100:+.2f}% · neto {x['net'].mean()*100:+.2f}% · relativo al mercado {x['rel_12'].mean()*100:+.2f}%")

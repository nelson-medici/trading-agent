"""
Backtest de la regla de rebote tras capitulación.

Regla: cuando un activo acumula en 24h una caída de Z desvíos o más (desvío = volatilidad horaria de
30 días × √24), se compra al cierre de esa hora y se mantiene H horas. Un disparo por activo cada 72h.
Se prueban variantes de salida (sin stop, stop por volatilidad) y se reporta por evento de mercado
(disparos a menos de 48h entre sí cuentan como un solo evento, porque no son independientes).

Uso (desde engine/):  poetry run python scripts/backtest_bounce.py --days 730
"""
import argparse, sys, warnings
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backtest_scalper import fetch  # noqa: E402

warnings.filterwarnings("ignore")
SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT", "LINK/USDT",
        "SUI/USDT", "NEAR/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT"]
FEE = 0.002


def trades_for(df: pd.DataFrame, z_thr: float, hold: int, stop_sigmas: float | None, cooldown: int = 72) -> list[dict]:
    c, l = df["close"].to_numpy(), df["low"].to_numpy()
    lc = np.log(df["close"]); sg = (lc.diff().rolling(720).std() * np.sqrt(24)).to_numpy()
    z = (lc.diff(24).to_numpy()) / sg
    out, last = [], -10**9
    for i in np.nonzero(z <= z_thr)[0]:
        if i - last < cooldown or i + hold >= len(c):
            continue
        last = i
        entry = c[i]; stop = entry * np.exp(-stop_sigmas * sg[i]) if stop_sigmas else 0.0
        exit_px, reason = c[i + hold], "tiempo"
        for j in range(i + 1, i + hold + 1):
            if stop and l[j] <= stop:
                exit_px, reason = stop, "stop"; break
        out.append({"ts": df.index[i], "z": z[i], "ret": exit_px / entry - 1 - FEE, "reason": reason,
                    "worst": l[i + 1:i + hold + 1].min() / entry - 1})
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=730)
    ap.add_argument("--cache", default=".bt_cache")
    a = ap.parse_args()
    cache = Path(a.cache); cache.mkdir(exist_ok=True)
    data = {}
    for s in SYMS:
        df = fetch(s, "1h", a.days, cache)
        df = df.assign(ts=pd.to_datetime(df["ts"], utc=True)).set_index("ts")
        data[s] = df[~df.index.duplicated()]
    print("Z   mantener  stop      trades eventos | por trade: gana  medio   mediana  peor   | por evento: medio (t)   positivos | mitad1 / mitad2 | stops")
    for z_thr in (-3.0, -3.5):
        for hold in (24, 48, 72):
            for stop in (None, 2.0, 3.0):
                tr = []
                for s, df in data.items():
                    for t in trades_for(df, z_thr, hold, stop):
                        tr.append({**t, "symbol": s})
                t = pd.DataFrame(tr).sort_values("ts")
                t["event"] = (t["ts"].diff() > pd.Timedelta(hours=48)).cumsum()
                g = t.groupby("event").agg(ts=("ts", "first"), ret=("ret", "mean"))
                mid = g["ts"].iloc[0] + (g["ts"].iloc[-1] - g["ts"].iloc[0]) / 2
                print(f"{z_thr:<4} {hold:>3}h     {('sin' if not stop else f'{stop}σ día'):8s} {len(t):>5} {len(g):>6}  | "
                      f"{(t['ret']>0).mean()*100:5.1f}% {t['ret'].mean()*100:+6.2f}% {t['ret'].median()*100:+6.2f}% {t['ret'].min()*100:+7.1f}% | "
                      f"{g['ret'].mean()*100:+6.2f}% (t={g['ret'].mean()/(g['ret'].std()/np.sqrt(len(g))):+.1f})  {(g['ret']>0).mean()*100:4.0f}%    | "
                      f"{g[g['ts']<mid]['ret'].mean()*100:+5.2f}% / {g[g['ts']>=mid]['ret'].mean()*100:+5.2f}% | {(t['reason']=='stop').mean()*100:3.0f}%")

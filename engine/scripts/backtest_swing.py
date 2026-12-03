"""
Estudio de reglas simples de swing (4h, solo long, spot) sobre un año de velas de Binance.

Reglas fijadas de antemano (sin optimizar parámetros) y resultado partido en dos mitades
para ver si lo que funciona en la primera se sostiene en la segunda.

Uso (desde engine/):  poetry run python scripts/backtest_swing.py --days 365
"""
import argparse, sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backtest_scalper import fetch  # noqa: E402

FEE = 0.001  # por lado
SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "DOGE/USDT", "AVAX/USDT", "LINK/USDT",
        "SUI/USDT", "NEAR/USDT", "HYPE/USDT", "INJ/USDT", "RENDER/USDT", "WLD/USDT"]


def stats(ret: pd.Series, trades: float) -> dict:
    eq = (1 + ret.fillna(0)).cumprod()
    half = len(ret) // 2
    h1 = (1 + ret.iloc[:half].fillna(0)).prod() - 1
    h2 = (1 + ret.iloc[half:].fillna(0)).prod() - 1
    return {"retorno_%": (eq.iloc[-1] - 1) * 100, "mitad1_%": h1 * 100, "mitad2_%": h2 * 100,
            "max_dd_%": ((eq / eq.cummax()) - 1).min() * 100, "operaciones": trades}


def per_asset(pos: pd.DataFrame, rets: pd.DataFrame) -> tuple[pd.Series, float]:
    """pos decidido al cierre de t se aplica al retorno de t+1; comisión en cada cambio."""
    held = pos.shift(1).fillna(0)
    turn = held.diff().abs().fillna(held.abs())
    net = held * rets - turn * FEE
    live = rets.notna()
    return (net.where(live).mean(axis=1)), float(turn.where(live).sum().sum() / 2)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--cache", default=".bt_cache")
    a = ap.parse_args()
    cache = Path(a.cache); cache.mkdir(exist_ok=True)

    data = {}
    for s in SYMS:
        df = fetch(s, "4h", a.days, cache)
        if len(df) > 300:
            data[s] = df.set_index(pd.to_datetime(df["ts"], utc=True))
    close = pd.DataFrame({s: d["close"] for s, d in data.items()})
    high = pd.DataFrame({s: d["high"] for s, d in data.items()})
    low = pd.DataFrame({s: d["low"] for s, d in data.items()})
    rets = close.pct_change()
    print(f"{len(close)} velas de 4h · {close.index[0]:%Y-%m-%d} → {close.index[-1]:%Y-%m-%d} · {len(data)} activos\n")

    out = {}
    out["Comprar y mantener (14 activos)"] = stats(rets.mean(axis=1), len(data))
    out["Comprar y mantener BTC"] = stats(rets["BTC/USDT"], 1)

    for n in (100, 200):  # tendencia: dentro solo si el precio está sobre su media
        pos = (close > close.rolling(n).mean()).astype(float).where(close.rolling(n).mean().notna(), 0)
        out[f"Tendencia: precio > media {n} velas"] = stats(*per_asset(pos, rets))

    # Compuerta de régimen: además de su propia media, BTC tiene que estar sobre la suya
    btc_up = (close["BTC/USDT"] > close["BTC/USDT"].rolling(100).mean())
    own = (close > close.rolling(100).mean())
    out["Tendencia propia Y de BTC (media 100)"] = stats(*per_asset(own.mul(btc_up, axis=0).astype(float), rets))
    out["Solo régimen BTC (BTC > media 100)"] = stats(*per_asset(pd.DataFrame({c: btc_up for c in close.columns}).astype(float).where(close.notna(), 0), rets))

    # Ruptura Donchian: entra al superar el máximo de 55 velas, sale al perder el mínimo de 20
    up = close > high.rolling(55).max().shift(1)
    dn = close < low.rolling(20).min().shift(1)
    pos = pd.DataFrame(np.nan, index=close.index, columns=close.columns)
    pos[up] = 1.0; pos[dn] = 0.0
    out["Ruptura 55 / salida 20"] = stats(*per_asset(pos.ffill().fillna(0), rets))

    # Momentum relativo: cada día, los 3 más fuertes de 14 días, solo si subieron
    look, k, step = 84, 3, 6
    mom = close.pct_change(look)
    w = pd.DataFrame(0.0, index=close.index, columns=close.columns)
    for i in range(look, len(close), step):
        row = mom.iloc[i].dropna()
        top = row[row > 0].nlargest(k).index
        w.iloc[i:i + step, [close.columns.get_loc(c) for c in top]] = 1.0 / k
    held = w.shift(1).fillna(0)
    turn = held.diff().abs().sum(axis=1).fillna(0)
    out["Momentum: top 3 de 14 días (si suben)"] = stats((held * rets).sum(axis=1) - turn * FEE, float(turn.sum() / 2 * k))

    # Igual que el anterior pero solo cuando BTC está sobre su media de 200 velas (filtro de régimen)
    regime = (close["BTC/USDT"] > close["BTC/USDT"].rolling(200).mean()).astype(float)
    w2 = w.mul(regime, axis=0)
    held = w2.shift(1).fillna(0)
    turn = held.diff().abs().sum(axis=1).fillna(0)
    out["Momentum top 3 + filtro BTC > media 200"] = stats((held * rets).sum(axis=1) - turn * FEE, float(turn.sum() / 2 * k))

    pd.set_option("display.width", 200)
    print(pd.DataFrame(out).T.round(1).to_string())

"""
Estudio de tramos (pisos y techos) — preregistrado en claude/swing-study-20261203.md.

Pregunta: ¿cuánto valen los tramos alcistas que se ven en el gráfico diario, y cuánto de eso captura
una regla ejecutable en tiempo real? ¿Mejora al bajar de temporalidad?

A) Techo teórico: oráculo que compra cada piso y vende cada techo (zigzag con umbral de reversión r),
   definido CON el futuro. No es operable; es la cota superior de lo que se dibujó.
B) Regla ejecutable (sin futuro): cruce EMA rápida/lenta sobre cierres; largo cuando la rápida está
   arriba, plano cuando está abajo. Entrada/salida al cierre siguiente. Variantes fijas de antemano:
   (20,50) y (50,200) en diario; (20,50) en 4h; (20,50) en 1h. Costo 0,10 % por lado.
C) Comprar y mantener como referencia.
Métricas: retorno total, CAGR, máxima caída, trades, win rate, profit factor, % del techo capturado.
Ensayos declarados: 4 reglas × 2 activos (diario) + 2 temporalidades en BTC = 10. Sin optimización.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

COST = 0.001  # por lado


def zigzag_oracle(close: pd.Series, r: float) -> tuple[float, int]:
    """Retorno multiplicativo de comprar en cada piso y vender en cada techo (pivotes zigzag r)."""
    c = close.to_numpy()
    pivots = []  # (idx, tipo)
    trend = 0
    last_ext_i = 0
    for i in range(1, len(c)):
        if trend >= 0 and c[i] < c[last_ext_i] * (1 - r):
            pivots.append((last_ext_i, "H")); trend = -1; last_ext_i = i
        elif trend <= 0 and c[i] > c[last_ext_i] * (1 + r):
            pivots.append((last_ext_i, "L")); trend = 1; last_ext_i = i
        elif (trend > 0 and c[i] > c[last_ext_i]) or (trend < 0 and c[i] < c[last_ext_i]) or trend == 0:
            if trend == 0:
                last_ext_i = i if c[i] > c[last_ext_i] else last_ext_i
            else:
                last_ext_i = i
    mult, legs, buy = 1.0, 0, None
    for i, t in pivots:
        if t == "L":
            buy = c[i]
        elif t == "H" and buy is not None:
            mult *= (c[i] / buy) * (1 - COST) ** 2; legs += 1; buy = None
    return mult, legs


def ema_cross(df: pd.DataFrame, fast: int, slow: int, bars_per_year: float) -> dict:
    c = df["Close"]
    ef, es = c.ewm(span=fast, adjust=False).mean(), c.ewm(span=slow, adjust=False).mean()
    sig = (ef > es).astype(int).shift(1).fillna(0)  # decidido al cierre, aplicado desde la vela siguiente
    ret = c.pct_change().fillna(0)
    turns = sig.diff().abs().fillna(0)
    strat = (1 + ret * sig) * (1 - COST * turns)
    eq = strat.cumprod()
    # trades
    trades = []
    entry = None
    for i in range(1, len(sig)):
        if sig.iloc[i] == 1 and sig.iloc[i - 1] == 0:
            entry = c.iloc[i]
        elif sig.iloc[i] == 0 and sig.iloc[i - 1] == 1 and entry is not None:
            trades.append(c.iloc[i] / entry * (1 - COST) ** 2 - 1); entry = None
    tr = np.array(trades)
    dd = (eq / eq.cummax() - 1).min()
    years = len(c) / bars_per_year
    wins = tr[tr > 0]; losses = tr[tr <= 0]
    return {
        "total_mult": float(eq.iloc[-1]), "cagr": float(eq.iloc[-1] ** (1 / years) - 1) if years > 0 else np.nan,
        "max_dd": float(dd), "trades": int(len(tr)), "win_rate": float((tr > 0).mean()) if len(tr) else np.nan,
        "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else np.inf,
        "avg_win": float(wins.mean()) if len(wins) else np.nan, "avg_loss": float(losses.mean()) if len(losses) else np.nan,
        "time_in_market": float(sig.mean()), "years": years,
    }


def buy_hold(df: pd.DataFrame, bars_per_year: float) -> dict:
    c = df["Close"]; eq = c / c.iloc[0]
    years = len(c) / bars_per_year
    return {"total_mult": float(eq.iloc[-1]), "cagr": float(eq.iloc[-1] ** (1 / years) - 1), "max_dd": float((eq / eq.cummax() - 1).min()), "years": years}


def main(data_dir: str):
    res = {}
    for sym in ("BTC-USD", "ETH-USD"):
        d = pd.read_pickle(f"{data_dir}/{sym}_1d.pkl")
        d = d[d.index >= "2017-01-01"] if sym == "BTC-USD" else d
        r = {"period": f"{d.index[0].date()} → {d.index[-1].date()}", "buy_hold": buy_hold(d, 365)}
        for z in (0.15, 0.30):
            m, legs = zigzag_oracle(d["Close"], z)
            r[f"oracle_zigzag_{int(z*100)}"] = {"total_mult": m, "legs": legs}
        r["ema20_50_1d"] = ema_cross(d, 20, 50, 365)
        r["ema50_200_1d"] = ema_cross(d, 50, 200, 365)
        res[sym] = r
    h = pd.read_pickle(f"{data_dir}/BTC-USD_1h.pkl")
    h4 = h.resample("4h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
    d2 = pd.read_pickle(f"{data_dir}/BTC-USD_1d.pkl"); d2 = d2[d2.index >= h.index[0].normalize()]
    res["BTC_same_2y_window"] = {
        "period": f"{h.index[0].date()} → {h.index[-1].date()}",
        "buy_hold": buy_hold(d2, 365),
        "ema20_50_1d": ema_cross(d2, 20, 50, 365),
        "ema20_50_4h": ema_cross(h4, 20, 50, 365 * 6),
        "ema20_50_1h": ema_cross(h, 20, 50, 365 * 24),
        "oracle_zigzag_15_1d": dict(zip(("total_mult", "legs"), zigzag_oracle(d2["Close"], 0.15))),
        "oracle_zigzag_5_4h": dict(zip(("total_mult", "legs"), zigzag_oracle(h4["Close"], 0.05))),
        "oracle_zigzag_2_1h": dict(zip(("total_mult", "legs"), zigzag_oracle(h["Close"], 0.02))),
    }
    print(json.dumps(res, indent=1, default=lambda x: round(x, 4) if isinstance(x, float) else str(x)))
    Path(f"{data_dir}/swings.json").write_text(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1])

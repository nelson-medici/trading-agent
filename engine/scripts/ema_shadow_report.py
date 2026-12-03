"""
Informe del shadow EMA20/50 diario (preregistro claude/ema-trend-shadow-prereg-20261203.md).

Recalcula de forma determinística, desde data/daily y la fecha de inicio registrada en data/ema_shadow_start.json,
los trades simulados (largo, entrada/salida en la apertura siguiente al cruce, costo 0,1 % por lado, empieza fuera)
y los compara con comprar y mantener sobre el mismo período. Descriptivo: la decisión se toma solo en los puntos
de revisión del preregistro.

Uso, desde engine/:  poetry run python scripts/ema_shadow_report.py [--out data/ema_shadow_report.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from src.research.daily_history import CRYPTO, DATA_DIR, EQUITIES  # noqa: E402
from src.research.ema_shadow import START_FILE, ema_state  # noqa: E402
import backtest_pivot_econ as bt  # noqa: E402  (simulate, trade_stats, curve_stats)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    if not START_FILE.exists():
        sys.exit("Todavía no hay shadow iniciado (falta data/ema_shadow_start.json).")
    start = pd.Timestamp(json.loads(START_FILE.read_text(encoding="utf-8"))["start"])
    rng = np.random.default_rng(7)
    out = {"start": str(start.date())}
    for cls, syms, ppy in (("crypto", list(CRYPTO), 365), ("equities", list(EQUITIES), 252)):
        trades, daily_s, daily_h, per = [], {}, {}, {}
        for sym in syms:
            p = DATA_DIR / f"{sym}_1d.pkl"
            if not p.exists():
                continue
            df = pd.read_pickle(p)
            st = ema_state(df["Close"])
            m = df.index >= start
            if m.sum() < 3:
                continue
            d = df[m]
            s = st[m]
            o, h, l, c = (d[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
            ret, tr, _ = bt.simulate(o, h, l, c, s["cross_up"].to_numpy(), np.zeros(len(d)), s["cross_dn"].to_numpy(), bt.P["cost_side"])
            daily_s[sym] = pd.Series(ret, index=d.index)
            bh = pd.Series(c).pct_change().fillna(0.0).to_numpy().copy()
            bh[0] = -bt.P["cost_side"]
            daily_h[sym] = pd.Series(bh, index=d.index)
            for (i, j, r, why) in tr:
                trades.append(r)
            per[sym] = {"trades": len(tr), "en_posicion_ahora": bool(tr and tr[-1][3] == "open_end")}
        if not daily_s:
            continue
        out[cls] = {
            "trades": bt.trade_stats(trades, rng),
            "curva_ema": bt.curve_stats(pd.DataFrame(daily_s).mean(axis=1), ppy),
            "curva_mantener": bt.curve_stats(pd.DataFrame(daily_h).mean(axis=1), ppy),
            "por_activo": per,
        }
        t = out[cls]["trades"]
        print(f"\n== {cls.upper()} desde {start.date()} ==")
        if t.get("n"):
            print(f"trades cerrados o abiertos al corte: n={t['n']}  media neta {t['mean_net']:+.2%}  win {t['win_rate']:.0%}")
        else:
            print("sin trades todavía")
        for k, lab in (("curva_ema", "EMA20/50"), ("curva_mantener", "Mantener")):
            c = out[cls][k]
            if "mult" in c:
                print(f"  {lab:9s} ×{c['mult']:.3f}  caída máx {c['max_dd']:.1%}  Sharpe {c['sharpe']}  ({c['days']} días)")
            else:
                print(f"  {lab:9s} {c['days']} días (insuficiente: curva desde 30 días)")
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()

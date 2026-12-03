"""
Backtest del ORB de apertura NY (30 min) sobre velas de 5m de Yahoo (máximo 60 días).

Usa la MISMA clase ORBIntradayStrategy que corre en producción, evaluada vela a vela como lo
hace el job intradía (una señal por símbolo y día). Salida: stop, target o cierre de sesión
(15:55 NY). Costos: comisión 0 (Alpaca) + 1 bp de spread por lado.

Preregistro (fijado antes de correr):
  - Hipótesis: la ruptura del rango 09:30–10:00 NY con volumen ≥ 1.3× cierra la sesión por
    encima del precio de entrada más veces que por debajo y con esperanza neta positiva.
  - Universo: SPY, QQQ, AAPL, MSFT, NVDA, TSLA, META, AMZN. Período: últimos 60 días hábiles.
  - Acierto = operación con PnL neto > 0. Criterio de aceptación para pasar de shadow a paper:
    n ≥ 30, esperanza neta por operación > 0 con IC 95% (bootstrap) que no incluya 0, y
    profit factor > 1.2. Si no se cumple, se mantiene en shadow y se registra como refutado
    para estos parámetros.

Uso: poetry run python scripts/backtest_orb_ny.py [--days 60] [--params '{"min_volume_ratio":1.5}']
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.strategies.orb import ORBIntradayStrategy  # noqa: E402

UNIVERSE = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "TSLA", "META", "AMZN"]
PARAMS = {"session_tz": "America/New_York", "range_start": "09:30", "range_minutes": 30, "max_entry": "12:00",
          "min_range_candles": 5, "min_volume_ratio": 1.3, "target_multiplier": 2.5, "stop_buffer_atr": 0.3}
SPREAD_BP = 1.0
NOTIONAL = 25.0
NY = "America/New_York"


def load(symbol: str, days: int, cache_dir: str = "") -> pd.DataFrame:
    cache = Path(cache_dir) / f"{symbol}_5m_{min(days, 60)}d.pkl" if cache_dir else None
    if cache is not None and cache.exists():
        return pd.read_pickle(cache)
    df = yf.Ticker(symbol).history(period=f"{min(days, 60)}d", interval="5m", auto_adjust=False)
    df = df.reset_index().rename(columns={"Datetime": "ts", "Open": "open", "High": "high", "Low": "low",
                                           "Close": "close", "Volume": "volume"})
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    # Yahoo incluye pre/post market en algunas series; nos quedamos con sesión regular
    local = df["ts"].dt.tz_convert(NY)
    mins = local.dt.hour * 60 + local.dt.minute
    df = df[(mins >= 9 * 60 + 30) & (mins < 16 * 60)]
    df = df[["ts", "open", "high", "low", "close", "volume"]].reset_index(drop=True)
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        df.to_pickle(cache)
    return df


def simulate(symbol: str, df: pd.DataFrame, params: dict) -> list[dict]:
    strat = ORBIntradayStrategy(params)
    trades = []
    df["day"] = df["ts"].dt.tz_convert(NY).dt.date
    days = sorted(df["day"].unique())
    for i, day in enumerate(days):
        if i < 2:
            continue  # historial para ATR/volumen
        hist = df[df["day"].isin(days[max(0, i - 2):i])]
        today = df[df["day"] == day].reset_index(drop=True)
        signal = None
        for k in range(len(today)):
            window = pd.concat([hist, today.iloc[:k + 1]], ignore_index=True)
            s = strat.evaluate(window[["ts", "open", "high", "low", "close", "volume"]], symbol)
            if s.action == "BUY":
                signal, entry_idx = s, k
                break
        if signal is None:
            continue
        entry = signal.entry_price * (1 + SPREAD_BP / 1e4)
        stop, target = signal.stop_price, signal.target_price
        exit_px, exit_reason, exit_ts = None, None, None
        for _, c in today.iloc[entry_idx + 1:].iterrows():
            if c["low"] <= stop:
                exit_px, exit_reason, exit_ts = stop, "stop", c["ts"]
                break
            if c["high"] >= target:
                exit_px, exit_reason, exit_ts = target, "target", c["ts"]
                break
        if exit_px is None:
            last = today.iloc[-1]
            exit_px, exit_reason, exit_ts = float(last["close"]), "eod", last["ts"]
        exit_px *= 1 - SPREAD_BP / 1e4
        ret = exit_px / entry - 1
        trades.append({"symbol": symbol, "day": str(day), "entry_ts": str(signal.ts), "exit_ts": str(exit_ts),
                       "entry": round(entry, 4), "exit": round(exit_px, 4), "reason": exit_reason,
                       "ret_pct": round(ret * 100, 3), "pnl_usd": round(ret * NOTIONAL, 3),
                       "vol_ratio": round(signal.metadata["vol_ratio"], 2), "rr": round(signal.metadata["rr"], 2),
                       "conf": signal.confidence})
    return trades


def summarize(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0}
    r = np.array([t["ret_pct"] for t in trades])
    wins, losses = r[r > 0], r[r <= 0]
    rng = np.random.default_rng(42)
    boot = np.array([rng.choice(r, len(r)).mean() for _ in range(5000)])
    return {
        "n": int(len(r)),
        "win_rate": round(float((r > 0).mean()), 3),
        "mean_ret_pct": round(float(r.mean()), 3),
        "ci95_mean_ret_pct": [round(float(np.percentile(boot, 2.5)), 3), round(float(np.percentile(boot, 97.5)), 3)],
        "median_ret_pct": round(float(np.median(r)), 3),
        "profit_factor": round(float(wins.sum() / -losses.sum()), 2) if losses.sum() < 0 else None,
        "total_pnl_usd_25": round(float(sum(t["pnl_usd"] for t in trades)), 2),
        "exits": {k: int(sum(1 for t in trades if t["reason"] == k)) for k in ("stop", "target", "eod")},
        "by_symbol": {s: {"n": int(sum(1 for t in trades if t["symbol"] == s)),
                          "mean_ret_pct": round(float(np.mean([t["ret_pct"] for t in trades if t["symbol"] == s])), 3)}
                      for s in sorted({t["symbol"] for t in trades})},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--params", type=str, default="{}")
    ap.add_argument("--out", type=str, default="")
    ap.add_argument("--cache", type=str, default="", help="directorio para cachear las velas de Yahoo")
    a = ap.parse_args()
    params = {**PARAMS, **json.loads(a.params)}
    all_trades = []
    for sym in UNIVERSE:
        df = load(sym, a.days, a.cache)
        t = simulate(sym, df, params)
        print(f"{sym}: {len(df)} velas, {df['ts'].min():%Y-%m-%d} → {df['ts'].max():%Y-%m-%d}, {len(t)} operaciones")
        all_trades += t
    summary = summarize(all_trades)
    print("\nPARAMS:", json.dumps(params))
    print("RESUMEN:", json.dumps(summary, indent=2))
    if a.out:
        Path(a.out).write_text(json.dumps({"params": params, "summary": summary, "trades": all_trades}, indent=2))


if __name__ == "__main__":
    main()

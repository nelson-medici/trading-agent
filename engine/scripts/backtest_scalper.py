"""
Backtest de las señales de entrada del scalper sobre velas históricas de Binance.

Usa el MISMO código de entrada que el engine (src.scalper.indicators.scalper_entry) y
simula la salida con stop / target / time-stop y comisión por lado. Sirve para responder,
con cientos de trades en vez de decenas, si una señal tiene ventaja real y en qué timeframe.

Uso (desde engine/):
    poetry run python scripts/backtest_scalper.py --days 14 --tf 1m 5m 15m

Supuestos (conservadores):
  - entrada al cierre de la vela que da la señal, sin slippage
  - si stop y target caen en la misma vela, cuenta como stop
  - una posición por símbolo a la vez; sin breakeven ni trailing
  - sesgo de dirección = micro-bias del propio scalp_score (el filtro SMA200 de 1h no se replica)
"""
import argparse, json, sys, time, urllib.request
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.scalper.indicators import scalper_entry, scalp_score, merged_params  # noqa: E402

HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]
TF_MIN = {"1m": 1, "5m": 5, "15m": 15}


def fetch(symbol: str, tf: str, days: int, cache: Path) -> pd.DataFrame:
    f = cache / f"{symbol.replace('/', '')}_{tf}_{days}d.parquet.csv"
    if f.exists():
        return pd.read_csv(f, parse_dates=["ts"])
    end = int(time.time() * 1000)
    start = end - days * 86_400_000
    rows, cur = [], start
    host = None
    while cur < end:
        data = None
        for h in ([host] if host else HOSTS):
            url = f"{h}/api/v3/klines?symbol={symbol.replace('/', '')}&interval={tf}&startTime={cur}&limit=1000"
            try:
                with urllib.request.urlopen(url, timeout=20) as r:
                    data = json.loads(r.read())
                host = h
                break
            except Exception:
                continue
        if not data:
            break
        rows += data
        cur = data[-1][0] + 1
        if len(data) < 1000:
            break
    df = pd.DataFrame([{"ts": pd.Timestamp(k[0], unit="ms", tz="UTC"), "open": float(k[1]), "high": float(k[2]),
                        "low": float(k[3]), "close": float(k[4]), "volume": float(k[5])} for k in rows])
    df.to_csv(f, index=False)
    return df


def confirmations(w: pd.DataFrame, short: bool) -> int:
    """Las mismas 3 confirmaciones que usa session.py (volumen, RSI, MACD)."""
    n = 0
    vol_avg = w["volume"].iloc[-20:].mean()
    if vol_avg > 0 and w["volume"].iloc[-1] / vol_avg >= 1.3:
        n += 1
    d = w["close"].diff()
    gain, loss = d.clip(lower=0).rolling(14).mean(), (-d.clip(upper=0)).rolling(14).mean()
    rsi = (100 - 100 / (1 + gain / loss.replace(0, 1e-10))).iloc[-1]
    if (not short and 25 <= rsi <= 50) or (short and 50 <= rsi <= 75):
        n += 1
    macd = w["close"].ewm(span=12).mean() - w["close"].ewm(span=26).mean()
    hist = (macd - macd.ewm(span=9).mean()).iloc[-1]
    if (not short and hist > 0) or (short and hist < 0):
        n += 1
    return n


def strategy_of(reason: str) -> str:
    r = reason.lower()
    for key, name in (("trend pullback", "trend_pullback"), ("vwap", "vwap"), ("orb", "orb_breakout"),
                      ("breakdown", "breakdown"), ("ruptura", "breakout"), ("rsi", "rsi"), ("bollinger", "bollinger")):
        if key in r:
            return name
    return "other"


def run(symbol: str, tf: str, df: pd.DataFrame, p: dict, window: int = 300) -> list[dict]:
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    hold_max = max(3, int(round(p["time_stop_min"] / 1)))  # same number of CANDLES as on 1m
    trades, i, n = [], window, len(df)
    while i < n - 1:
        w = df.iloc[i - window + 1: i + 1]
        px = c[i]
        try:
            _, _, _, bias = scalp_score(w, p)
            sig = scalper_entry(w, px, px, p, bias_direction=bias)
        except Exception:
            i += 1
            continue
        if not sig.ok:
            i += 1
            continue
        short = bool(sig.detail and sig.detail.get("side") == "SHORT")
        entry, stop, target = float(sig.entry), float(sig.stop), float(sig.target)
        risk = abs(entry - stop)
        if risk <= 0:
            i += 1
            continue
        exit_px, reason, mfe, j = None, "time_stop", 0.0, i
        for j in range(i + 1, min(i + 1 + hold_max, n)):
            fav = (entry - l[j]) if short else (h[j] - entry)
            adv_hit = (h[j] >= stop) if short else (l[j] <= stop)
            tgt_hit = (l[j] <= target) if short else (h[j] >= target)
            if adv_hit:
                exit_px, reason = stop, "stop"
                break
            mfe = max(mfe, fav)
            if tgt_hit:
                exit_px, reason = target, "target"
                break
        if exit_px is None:
            exit_px = c[j]
        gross = ((entry - exit_px) if short else (exit_px - entry)) / entry
        fee = 2 * p["commission_per_side_pct"]
        trades.append({"symbol": symbol, "tf": tf, "ts": df["ts"].iloc[i], "strategy": strategy_of(sig.reason),
                       "side": "SHORT" if short else "LONG", "risk_pct": risk / entry, "reason": reason,
                       "gross_pct": gross, "net_pct": gross - fee, "r_net": (gross - fee) / (risk / entry),
                       "r_gross": gross / (risk / entry), "mfe_r": mfe / risk, "conf": confirmations(w, short),
                       "bars": j - i})
        i = j + 1
    return trades


def summarize(t: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    g = t.groupby(by)
    out = g.agg(trades=("r_net", "size"), win_rate=("r_net", lambda x: (x > 0).mean() * 100),
                exp_R_neto=("r_net", "mean"), exp_R_bruto=("r_gross", "mean"),
                neto_pct_total=("net_pct", lambda x: x.sum() * 100),
                riesgo_pct=("risk_pct", lambda x: x.mean() * 100),
                llega_1R=("mfe_r", lambda x: (x >= 1).mean() * 100))
    return out.round(2)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--tf", nargs="+", default=["1m", "5m", "15m"])
    ap.add_argument("--symbols", nargs="+", default=["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT",
                    "DOGE/USDT", "AVAX/USDT", "LINK/USDT", "SUI/USDT", "NEAR/USDT", "HYPE/USDT", "INJ/USDT",
                    "RENDER/USDT", "WLD/USDT"])
    ap.add_argument("--config", help="JSON con overrides de scalper.config")
    ap.add_argument("--out", default="backtest_trades.csv")
    ap.add_argument("--cache", default=".bt_cache")
    a = ap.parse_args()

    overrides = json.loads(Path(a.config).read_text()) if a.config else {}
    p = merged_params({**overrides, "enforce_windows": False})
    cache = Path(a.cache); cache.mkdir(exist_ok=True)
    all_trades = []
    for tf in a.tf:
        for sym in a.symbols:
            t0 = time.time()
            df = fetch(sym, tf, a.days, cache)
            if len(df) < 400:
                print(f"{sym} {tf}: sin datos suficientes ({len(df)})", flush=True)
                continue
            tr = run(sym, tf, df, p)
            all_trades += tr
            print(f"{sym} {tf}: {len(df)} velas → {len(tr)} trades ({time.time() - t0:.0f}s)", flush=True)
            pd.DataFrame(all_trades).to_csv(a.out, index=False)
    t = pd.DataFrame(all_trades)
    if t.empty:
        sys.exit("sin trades")
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 20)
    print("\n== Por timeframe ==\n", summarize(t, ["tf"]))
    print("\n== Por timeframe y estrategia ==\n", summarize(t, ["tf", "strategy", "side"]))
    print("\n== Por timeframe y nº de confirmaciones ==\n", summarize(t, ["tf", "conf"]))

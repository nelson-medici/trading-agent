"""
E13: entrada escalonada en capitulación de BTC/ETH (backtest de desarrollo, preregistrado).

Preregistro (fuente de verdad, no se cambia ninguna definición):
  engine/docs/prereg-e13-capitulacion-escalonada-20261207.md

Resumen de la regla: z24 = retorno 24 h / (σ horaria 30 d · √24). Evento = primer cruce de z24 ≤ −3 tras ≥ 72 h sin estar
en un evento del mismo activo (el evento dura hasta 72 h después del último tramo). Tramos T1/T2/T3 al cruzar −3/−4,5/−6,
1/3 del nocional cada uno, a la apertura de la vela siguiente al cruce. Salida de todos los tramos al cierre 72 h después
del último tramo; stop de desastre −18 % sobre el precio medio (evaluado con el low de cada vela). Costo 0,20 % por tramo
(sensibilidad 0,40 %). Bases: (a) entrada única T1 + 72 h, (b) no operar, (c) comprar en T1 y mantener 7 días,
(d) escalonado por régimen EMA20>EMA50 diario.

Datos: velas 1h de Binance spot (API pública), 2017-08-17 → 2024-11-30. El script se NIEGA a usar datos posteriores.
No hay red a Binance desde la nube: corre en la notebook del motor (lo dispara src/research/e13_dev.py, una sola vez).

Uso (desde engine/):  python scripts/backtest_e13_ladder.py
Métrica primaria (enmienda v1.1): retorno neto sobre CAPITAL DESPLEGADO por evento (media simple de los tramos ejecutados,
nocional igual por tramo). Secundaria informativa, que no decide: retorno sobre la asignación completa (no ejecutados = 0).
Salida: data/e13_dev.json, data/e13_dev.log y una línea en data/trial_registry.jsonl (ignorado por git; la corrida
automática no escribe en archivos versionados). Al terminar inserta una fila en alerts (category research) para que las
sesiones en la nube vean el resultado. Lockfile data/e13_dev.lock contra doble corrida.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ENGINE = Path(__file__).resolve().parents[1]
DATA = ENGINE / "data"
REGISTRY = ENGINE / "data" / "trial_registry.jsonl"  # ignorado por git (como backtest_pivot_econ)
LOCK_NAME = "e13_dev.lock"
LOCK_MAX_AGE_S = 4 * 3600
PREREG = ENGINE / "docs" / "prereg-e13-capitulacion-escalonada-20261207.md"

SYMBOLS = ["BTCUSDT", "ETHUSDT"]
START = pd.Timestamp("2017-08-17", tz="UTC")
LAST_ALLOWED = pd.Timestamp("2024-11-30 23:59:59", tz="UTC")  # nunca usar datos posteriores
END_EXCLUSIVE = pd.Timestamp("2024-12-01", tz="UTC")
HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]
PAUSE_S = 0.3

THRESHOLDS = (-3.0, -4.5, -6.0)  # T1, T2, T3
HOLD = 72                        # horas tras el último tramo (y tras T1 en la base a)
HOLD_C = 168                     # base c: 7 días
COOLDOWN = 72                    # horas sin estar en evento antes de un nuevo evento
STOP = 0.18
FEE = 0.002
FEE_SENS = 0.004
LINK_HOURS = 24                  # BTC y ETH a ≤ 24 h = una fecha independiente
B = 10_000
SEED = 13
ALPHA = 0.025
MIN_DATES = 20
EXPERIMENT = "e13-ladder-v1"
PREREG_VERSION = "1.1"


# --------------------------------------------------------------------------- datos y guardias
def assert_no_future(df: pd.DataFrame) -> None:
    """Guardia: el período posterior a 2024-11-30 ya fue visto o es para sombra; no se usa jamás."""
    if len(df) and df.index.max() > LAST_ALLOWED:
        raise ValueError(f"datos posteriores a 2024-11-30 rechazados (último: {df.index.max()})")


def _open(url: str):
    return urllib.request.urlopen(url, timeout=30)


def _download(symbol: str) -> pd.DataFrame:
    rows, cur = [], int(START.timestamp() * 1000)
    end = int(END_EXCLUSIVE.timestamp() * 1000) - 1
    host = None
    while cur < end:
        data, last_err = None, None
        for h in ([host] if host else HOSTS):
            url = f"{h}/api/v3/klines?symbol={symbol}&interval=1h&startTime={cur}&endTime={end}&limit=1000"
            try:
                with _open(url) as r:
                    data = json.loads(r.read())
                host = h
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
        if data is None:
            raise RuntimeError(f"descarga fallida {symbol}: {last_err}")
        if not data:
            break
        rows += data
        cur = data[-1][0] + 1
        time.sleep(PAUSE_S)  # rate limit
        if len(data) < 1000:
            break
    df = pd.DataFrame([{"ts": pd.Timestamp(k[0], unit="ms", tz="UTC"), "open": float(k[1]), "high": float(k[2]),
                        "low": float(k[3]), "close": float(k[4]), "volume": float(k[5])} for k in rows])
    return df.drop_duplicates("ts").set_index("ts").sort_index()


def load_symbol(symbol: str, data_dir: Path = DATA) -> pd.DataFrame:
    data_dir.mkdir(parents=True, exist_ok=True)
    f = data_dir / f"binance_1h_{symbol}_20170817_20241130.pkl"
    df = None
    if f.exists():
        try:
            df = pd.read_pickle(f)
        except Exception as e:  # noqa: BLE001  caché corrupta: se borra y se re-descarga una vez
            print(f"caché corrupta {f.name} ({e}); se borra y se re-descarga", file=sys.stderr)
            f.unlink(missing_ok=True)
    if df is None:
        df = _download(symbol)
        assert_no_future(df)
        tmp = f.with_name(f.name + f".tmp{os.getpid()}")
        df.to_pickle(tmp)
        os.replace(tmp, f)  # atómico: nunca queda un .pkl a medio escribir
    assert_no_future(df)
    return df


def count_gaps(df: pd.DataFrame) -> int:
    """Informativo: cantidad de huecos > 1 h entre velas consecutivas (no cambia ninguna métrica)."""
    if len(df) < 2:
        return 0
    return int((df.index.to_series().diff().dropna() > pd.Timedelta(hours=1)).sum())


# --------------------------------------------------------------------------- señal
def z24(close: pd.Series) -> np.ndarray:
    """Retorno log 24 h / (σ horaria de 720 velas · √24), solo con datos hasta la vela (como backtest_bounce)."""
    lc = np.log(close)
    sg = lc.diff().rolling(720).std() * np.sqrt(24)
    return (lc.diff(24) / sg).to_numpy()


def _wavg(prices: list[float]) -> float:
    """Precio medio de costo con nocional igual por tramo: n / Σ(1/p) (media armónica)."""
    return len(prices) / sum(1.0 / p for p in prices)


def simulate_ladder(o, l, c, z, i1: int) -> dict | None:
    """Escalonado a partir del cruce T1 en la vela i1. None si los datos se acaban antes de la salida."""
    n = len(c)
    sched: list[int] = []
    entries: list[tuple[int, float]] = []
    state = {"k": 0, "last": i1}

    def cross_check(ci: int) -> None:
        while state["k"] < len(THRESHOLDS) and z[ci] <= THRESHOLDS[state["k"]]:
            sched.append(ci + 1)  # apertura de la vela siguiente
            state["k"] += 1
            state["last"] = ci

    cross_check(i1)
    j, mae = i1 + 1, 0.0
    while True:
        if j >= n:
            return None
        while sched and sched[0] == j:
            sched.pop(0)
            entries.append((j, float(o[j])))
        px = [p for _, p in entries]
        avg = _wavg(px)
        mae = min(mae, float(l[j]) / avg - 1)
        stop = avg * (1 - STOP)
        if l[j] <= stop:
            exit_px, reason = stop, "stop"
            break
        if j >= state["last"] + HOLD:
            exit_px, reason = float(c[j]), "tiempo"
            break
        cross_check(j)  # j < último+72 → la entrada j+1 cae dentro del evento
        j += 1
    return {"entry_idx": [i for i, _ in entries], "entries": px, "exit_px": exit_px, "exit_idx": j, "reason": reason,
            "mae": mae, "last_cross": state["last"], "event_end": state["last"] + HOLD}


def simulate_single(o, l, c, i1: int) -> dict | None:
    """Base (a): todo el nocional en T1 (apertura i1+1), salida al cierre de i1+72, mismo stop −18 %."""
    if i1 + HOLD >= len(c):
        return None
    p, stop, mae = float(o[i1 + 1]), float(o[i1 + 1]) * (1 - STOP), 0.0
    for j in range(i1 + 1, i1 + HOLD + 1):
        mae = min(mae, float(l[j]) / p - 1)
        if l[j] <= stop:
            return {"entry": p, "exit_px": stop, "reason": "stop", "mae": mae}
    return {"entry": p, "exit_px": float(c[i1 + HOLD]), "reason": "tiempo", "mae": mae}


def simulate_hold7(o, c, i1: int) -> dict | None:
    """Base (c): compra a la apertura siguiente al cruce y mantiene 7 días (sin stop)."""
    if i1 + HOLD_C >= len(c):
        return None
    return {"entry": float(o[i1 + 1]), "exit_px": float(c[i1 + HOLD_C])}


def ladder_ret_deployed(entries: list[float], exit_px: float, fee: float) -> float:
    """PRIMARIA (v1.1): retorno neto sobre capital desplegado = media simple del retorno neto de los tramos ejecutados
    (nocional igual por tramo, costo por tramo). Con stop, todos salen a exit_px (precio del stop)."""
    return sum(exit_px / p - 1 - fee for p in entries) / len(entries)


def ladder_ret(entries: list[float], exit_px: float, fee: float) -> float:
    """SECUNDARIA (informativa): % sobre la asignación completa: 1/3 por tramo, no ejecutados = capital ocioso (0)."""
    return sum((exit_px / p - 1 - fee) / len(THRESHOLDS) for p in entries)


def single_ret(entry: float, exit_px: float, fee: float) -> float:
    return exit_px / entry - 1 - fee


def daily_regime(df: pd.DataFrame) -> pd.Series:
    """EMA20>EMA50 sobre cierres diarios (resample de 1h). Solo días completos; indexado por inicio de día (UTC).
    Es causal: el valor de un día depende solo de ese día y los anteriores."""
    cnt = df["close"].resample("1D").count()
    last = df["close"].resample("1D").last()
    daily = last[cnt == 24].dropna()
    ema20 = daily.ewm(span=20, adjust=False).mean()
    ema50 = daily.ewm(span=50, adjust=False).mean()
    out = pd.Series(np.where(ema20 > ema50, "alcista", "bajista"), index=daily.index)
    return out.iloc[50:]  # con menos de 50 días de calentamiento no hay régimen


def regime_at(reg: pd.Series, entry_ts: pd.Timestamp) -> str:
    """Régimen con el último día completo que terminó a o antes de la entrada."""
    ok = reg[reg.index + pd.Timedelta(days=1) <= entry_ts]
    return str(ok.iloc[-1]) if len(ok) else "sin_dato"


def find_events(df: pd.DataFrame, z: np.ndarray | None = None, asset: str = "") -> tuple[list[dict], int]:
    """Eventos del activo (todos los bases sobre los mismos eventos). Devuelve (eventos, descartados por fin de datos)."""
    if z is None:
        z = z24(df["close"])
    o, l, c = df["open"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    reg = daily_regime(df)
    events, dropped, allowed = [], 0, 0
    for i1 in np.nonzero(z <= THRESHOLDS[0])[0]:
        if i1 < allowed:
            continue
        lad = simulate_ladder(o, l, c, z, int(i1))
        if lad is None:
            dropped += 1
            break  # datos agotados
        allowed = lad["event_end"] + COOLDOWN  # el evento (planificado) dura hasta último+72; luego ≥72 h libres
        a = simulate_single(o, l, c, int(i1))
        h7 = simulate_hold7(o, c, int(i1))
        if a is None or h7 is None:
            dropped += 1
            continue
        decision = df.index[i1] + pd.Timedelta(hours=1)  # cierre de la vela del cruce
        events.append({"asset": asset, "ts": decision, "i1": int(i1), "z": float(z[i1]),
                       "regime": regime_at(reg, decision), "ladder": lad, "single": a, "hold7": h7})
    return events, dropped


def independent_dates(events: list[dict]) -> list[int]:
    """Id de fecha por evento: BTC y ETH a ≤ 24 h entre sí (encadenado) cuentan como una fecha."""
    order = sorted(range(len(events)), key=lambda k: events[k]["ts"])
    ids, cur, prev = [0] * len(events), -1, None
    for k in order:
        t = events[k]["ts"]
        if prev is None or t - prev > pd.Timedelta(hours=LINK_HOURS):
            cur += 1
        ids[k], prev = cur, t
    return ids


# --------------------------------------------------------------------------- estadística
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    ctr = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (float(ctr - h), float(ctr + h))


def summarize(r: np.ndarray) -> dict:
    n = len(r)
    if n == 0:
        return {"n": 0}
    k = int((r > 0).sum())
    lo, hi = wilson(k, n)
    return {"n": n, "mean_pct": float(r.mean() * 100), "median_pct": float(np.median(r) * 100),
            "pos_pct": 100 * k / n, "wilson95_pct": [lo * 100, hi * 100], "worst_pct": float(r.min() * 100)}


def cluster_boot(values: np.ndarray, dates: np.ndarray, idx: np.ndarray) -> np.ndarray:
    """Bootstrap por fecha: remuestrea fechas con reemplazo (los eventos de una fecha van juntos); estadístico = media
    por evento de la muestra."""
    nd = int(dates.max()) + 1
    S = np.bincount(dates, weights=values, minlength=nd)
    C = np.bincount(dates, minlength=nd).astype(float)
    return S[idx].sum(1) / C[idx].sum(1)


def boot_p(values: np.ndarray, dates: np.ndarray, idx: np.ndarray) -> tuple[float, float]:
    """p unilateral de H0: media ≤ 0 (bootstrap centrado), con corrección (k+1)/(B+1)."""
    obs = float(values.mean())
    bs = cluster_boot(values, dates, idx)
    k = int(((bs - obs) >= obs).sum())
    return (k + 1) / (len(bs) + 1), obs


def evaluate(events: list[dict], dropped: int = 0, boots: int = B, seed: int = SEED) -> dict:
    """Todas las métricas y el veredicto preregistrado."""
    ev = sorted(events, key=lambda e: e["ts"])
    dates = np.array(independent_dates(ev), dtype=int) if ev else np.array([], dtype=int)
    out: dict = {"experiment": EXPERIMENT, "events_dropped_end_of_data": dropped, "n_events": len(ev),
                 "n_dates": int(dates.max() + 1) if len(ev) else 0}
    if not ev:
        out["verdict"] = "no_concluyente"
        out["verdict_reason"] = "sin eventos"
        return out
    R = {}
    for tag, fee in (("fee020", FEE), ("fee040", FEE_SENS)):
        R[tag] = {"lad": np.array([ladder_ret_deployed(e["ladder"]["entries"], e["ladder"]["exit_px"], fee) for e in ev]),
                  "lad_alloc": np.array([ladder_ret(e["ladder"]["entries"], e["ladder"]["exit_px"], fee) for e in ev]),
                  "a": np.array([single_ret(e["single"]["entry"], e["single"]["exit_px"], fee) for e in ev]),
                  "c": np.array([single_ret(e["hold7"]["entry"], e["hold7"]["exit_px"], fee) for e in ev]),
                  "b": np.zeros(len(ev))}
    ts = [e["ts"] for e in ev]
    reg = np.array([e["regime"] for e in ev])
    # mitades temporales por fecha independiente (primera mitad de las fechas / segunda)
    nd = out["n_dates"]
    half = (dates >= (nd + 1) // 2).astype(int)
    rl, ra = R["fee020"]["lad"], R["fee020"]["a"]
    out["metric_primary"] = "deployed"  # retorno sobre capital desplegado; "lad" = deployed, "lad_alloc" = allocation
    out["prereg_version"] = PREREG_VERSION
    out["variants"] = {tag: {k: summarize(v) for k, v in R[tag].items()} for tag in R}
    out["mae_mean_pct"] = {"ladder": float(np.mean([e["ladder"]["mae"] for e in ev]) * 100),
                           "single": float(np.mean([e["single"]["mae"] for e in ev]) * 100)}
    out["tranches_mean"] = float(np.mean([len(e["ladder"]["entries"]) for e in ev]))
    out["tranches_dist"] = {str(k): int(sum(len(e["ladder"]["entries"]) == k for e in ev)) for k in (1, 2, 3)}
    out["stops"] = {"ladder": int(sum(e["ladder"]["reason"] == "stop" for e in ev)),
                    "single": int(sum(e["single"]["reason"] == "stop" for e in ev))}
    out["by_regime"] = {g: {"n": int((reg == g).sum()), "ladder": summarize(rl[reg == g]),
                            "single": summarize(ra[reg == g]), "hold7": summarize(R["fee020"]["c"][reg == g]),
                            "delta_mean_pct": float((rl - ra)[reg == g].mean() * 100) if (reg == g).any() else None}
                        for g in ("alcista", "bajista", "sin_dato")}
    out["by_half"] = {str(h + 1): {"n": int((half == h).sum()), "from": str(min(t for t, hh in zip(ts, half) if hh == h)),
                                   "ladder": summarize(rl[half == h]), "single": summarize(ra[half == h]),
                                   "delta_mean_pct": float((rl - ra)[half == h].mean() * 100)}
                      for h in (0, 1) if (half == h).any()}
    out["by_asset"] = {s: {"n": int(sum(e["asset"] == s for e in ev))} for s in sorted({e["asset"] for e in ev})}
    # bootstrap por fecha (misma remuestra para H1 y H2)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, nd, size=(boots, nd))
    p1, d_obs = boot_p(rl - ra, dates, idx)
    p2, m_obs = boot_p(rl, dates, idx)
    out["H1"] = {"delta_mean_pct": d_obs * 100, "p": p1, "alpha": ALPHA}
    out["H2"] = {"mean_pct": m_obs * 100, "p": p2, "alpha": ALPHA}
    out["secondary_allocation"] = {
        "note": "informativo, no decide: retorno sobre la asignacion completa (tramos no ejecutados = 0)",
        "ladder_allocation": summarize(R["fee020"]["lad_alloc"]),
        "delta_mean_pct_vs_single": float((R["fee020"]["lad_alloc"] - ra).mean() * 100)}
    out["sensitivity_fee040"] = {"ladder_mean_pct": float(R["fee040"]["lad"].mean() * 100),
                                 "single_mean_pct": float(R["fee040"]["a"].mean() * 100),
                                 "delta_mean_pct": float((R["fee040"]["lad"] - R["fee040"]["a"]).mean() * 100)}
    worst_l, worst_a = float(rl.min()), float(ra.min())
    d_halves = [out["by_half"][h]["delta_mean_pct"] for h in out["by_half"]]
    checks = {"fechas>=20": nd >= MIN_DATES, "H1_p<0.025": p1 < ALPHA, "peor_no_peor_que_a": worst_l >= worst_a,
              "delta>0_en_ambas_mitades": len(d_halves) == 2 and all(d > 0 for d in d_halves)}
    out["criteria"] = {k: bool(v) for k, v in checks.items()}
    if all(checks.values()):
        out["verdict"] = "pasa_a_sombra"
    elif nd < MIN_DATES:
        out["verdict"] = "no_concluyente"  # sin las fechas mínimas no hay potencia para decidir
    else:
        out["verdict"] = "rechazado"
    return out


def render_text(res: dict) -> str:
    L = [f"E13 escalonado - desarrollo 2017-08-17 -> 2024-11-30 ({res['experiment']})",
         f"eventos={res['n_events']} fechas independientes={res['n_dates']} descartados fin de datos={res['events_dropped_end_of_data']}"]
    if "variants" not in res:
        L.append(f"veredicto: {res['verdict']} ({res.get('verdict_reason', '')})")
        return "\n".join(L)

    def row(name, s):
        return (f"  {name:<22} n={s['n']:>3} media={s['mean_pct']:+6.2f}% mediana={s['median_pct']:+6.2f}% "
                f"pos={s['pos_pct']:4.0f}% [{s['wilson95_pct'][0]:.0f},{s['wilson95_pct'][1]:.0f}] peor={s['worst_pct']:+7.2f}%"
                if s["n"] else f"  {name:<22} n=0")
    for tag, lab in (("fee020", "costo 0,20 % por tramo"), ("fee040", "sensibilidad 0,40 %")):
        L.append(f"[{lab}]")
        for k, nm in (("lad", "escalonado (desplegado)"), ("lad_alloc", "escalon. (asignacion)*"), ("a", "(a) entrada unica"), ("b", "(b) no operar"), ("c", "(c) mantener 7d")):
            L.append(row(nm, res["variants"][tag][k]))
    L.append("  * secundaria informativa (no decide); la primaria es el retorno sobre capital desplegado (v1.1)")
    L.append(f"MAE media: escalonado {res['mae_mean_pct']['ladder']:+.2f}% / unica {res['mae_mean_pct']['single']:+.2f}%")
    L.append(f"tramos medios {res['tranches_mean']:.2f} dist={res['tranches_dist']} stops={res['stops']}")
    for g, v in res["by_regime"].items():
        if v["n"]:
            L.append(f"(d) regimen {g}: n={v['n']} dif={v['delta_mean_pct']:+.2f}%"); L.append(row("  escalonado", v["ladder"]))
            L.append(row("  unica", v["single"])); L.append(row("  mantener 7d", v["hold7"]))
    for h, v in res["by_half"].items():
        L.append(f"mitad {h} (desde {v['from'][:10]}): n={v['n']} dif={v['delta_mean_pct']:+.2f}%")
    L.append(f"H1 dif media={res['H1']['delta_mean_pct']:+.3f}% p={res['H1']['p']:.4f} (alfa {ALPHA})")
    L.append(f"H2 media={res['H2']['mean_pct']:+.3f}% p={res['H2']['p']:.4f} (alfa {ALPHA})")
    L.append(f"criterios: {res['criteria']}")
    L.append(f"VEREDICTO: {res['verdict']}")
    return "\n".join(L)


def registry_append(entry: dict, path: Path = REGISTRY) -> None:
    entry = {"ts": datetime.now(timezone.utc).isoformat(), **entry}
    with open(path, "a") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def _jsonable(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    raise TypeError(type(o))


def acquire_lock(path: Path, max_age_s: float = LOCK_MAX_AGE_S) -> bool:
    """Creación exclusiva. Si existe y es más joven que max_age_s, False (otra corrida activa); si es más vieja, se reemplaza."""
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - path.stat().st_mtime
            except FileNotFoundError:
                continue
            if age < max_age_s:
                return False
            path.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w") as f:
            f.write(f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}\n")
        return True
    return False


def release_lock(path: Path) -> None:
    path.unlink(missing_ok=True)


def alert_row(res: dict) -> dict:
    """Fila para la tabla alerts (category research) con el resumen corto de la corrida de desarrollo."""
    h1, v = res.get("H1", {}), res.get("variants", {}).get("fee020", {})
    lad, single = v.get("lad", {}), v.get("a", {})
    fmt = lambda x, f: (f % x) if isinstance(x, (int, float)) else "n/d"  # noqa: E731
    msg = (f"E13 dev: {res['verdict']} · fechas={res['n_dates']} · Δ desplegado={fmt(h1.get('delta_mean_pct'), '%+.2f')}% "
           f"(p={fmt(h1.get('p'), '%.4f')}) · escalonado={fmt(lad.get('mean_pct'), '%+.2f')}% · única={fmt(single.get('mean_pct'), '%+.2f')}%")
    meta = {"experiment": res["experiment"], "verdict": res["verdict"], "n_events": res["n_events"], "n_dates": res["n_dates"],
            "H1": res.get("H1"), "H2": res.get("H2"), "criteria": res.get("criteria"),
            "ladder_deployed_mean_pct": lad.get("mean_pct"), "single_mean_pct": single.get("mean_pct"),
            "prereg_version": res.get("prereg_version"), "data_gaps_gt_1h": res.get("data_gaps_gt_1h")}
    return {"level": "info", "category": "research", "title": "E13 dev: " + res["verdict"], "message": msg,
            "metadata": json.loads(json.dumps(meta, default=_jsonable))}


def post_alert(res: dict, db=None) -> bool:
    """Un insert en alerts con el cliente del motor. Si falla, se loguea y no se rompe la corrida."""
    try:
        if db is None:
            sys.path.insert(0, str(ENGINE))
            from src.core.db import get_db
            db = get_db()
        asyncio.run(db.insert("alerts", alert_row(res)))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"alerta E13 no insertada: {e}", file=sys.stderr)
        return False


def run(data_dir: Path = DATA, registry: Path | None = None, boots: int = B, notify=None) -> dict:
    """Orden: log → registro local → JSON (marca 'hecho') → alerta (notify(res), opcional, nunca rompe la corrida)."""
    registry = registry or REGISTRY
    events, dropped, gaps = [], 0, {}
    for s in SYMBOLS:
        df = load_symbol(s, data_dir)
        gaps[s] = count_gaps(df)
        ev, d = find_events(df, asset=s)
        events += ev
        dropped += d
    res = evaluate(events, dropped, boots=boots)
    res["prereg_version"] = PREREG_VERSION
    res["data_gaps_gt_1h"] = gaps
    res["prereg_sha256_16"] = hashlib.sha256(PREREG.read_bytes()).hexdigest()[:16] if PREREG.exists() else None
    res["events"] = [{"asset": e["asset"], "ts": e["ts"].isoformat(), "z": e["z"], "regime": e["regime"],
                      "tranches": len(e["ladder"]["entries"]), "reason": e["ladder"]["reason"],
                      "ret_ladder_deployed_pct": ladder_ret_deployed(e["ladder"]["entries"], e["ladder"]["exit_px"], FEE) * 100,
                      "ret_ladder_allocation_pct": ladder_ret(e["ladder"]["entries"], e["ladder"]["exit_px"], FEE) * 100,
                      "ret_single_pct": single_ret(e["single"]["entry"], e["single"]["exit_px"], FEE) * 100,
                      "ret_hold7_pct": single_ret(e["hold7"]["entry"], e["hold7"]["exit_px"], FEE) * 100}
                     for e in sorted(events, key=lambda e: e["ts"])]
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "e13_dev.log").write_text(render_text(res) + "\n", encoding="utf-8")
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry_append({"experiment": EXPERIMENT, "mode": "dev", "n_events": res["n_events"], "n_dates": res["n_dates"],
                     "H1_delta_pct": res.get("H1", {}).get("delta_mean_pct"), "H1_p": res.get("H1", {}).get("p"),
                     "H2_mean_pct": res.get("H2", {}).get("mean_pct"), "H2_p": res.get("H2", {}).get("p"),
                     "criteria": res.get("criteria"), "verdict": res["verdict"],
                     "prereg_version": PREREG_VERSION, "metric_primary": "deployed",
                     "prereg_sha256_16": res["prereg_sha256_16"]}, registry)
    (data_dir / "e13_dev.json").write_text(json.dumps(res, default=_jsonable, indent=2), encoding="utf-8")
    if notify is not None:
        try:
            notify(res)
        except Exception as e:  # noqa: BLE001
            print(f"notify falló: {e}", file=sys.stderr)
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--no-alert", action="store_true")
    a = ap.parse_args()
    lock = Path(a.data_dir) / LOCK_NAME
    if not acquire_lock(lock):
        print(f"otra corrida E13 activa (lock {lock} < 4 h); no se lanza", file=sys.stderr)
        sys.exit(0)
    try:
        r = run(Path(a.data_dir), notify=None if a.no_alert else post_alert)
        print(render_text(r))
    finally:
        release_lock(lock)
    sys.exit(0)

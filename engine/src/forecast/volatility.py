"""
Pronóstico de eventos de volatilidad: probabilidad de un movimiento grande en las próximas horas.

Responde "¿viene movimiento?", NO "¿hacia dónde?". El estudio de anticipación (dic-2026) mostró que
el tamaño del movimiento es anticipable (AUC ~0,73 a 4h fuera de muestra) y el sentido no.

"Movimiento grande" = el precio se aleja al menos BARRIER desvíos del horizonte (σ horaria de 30 días × √H)
en cualquier sentido dentro de las próximas H horas.

El modelo es una regresión logística sobre observables de velas de 1h, todos con ventanas ≤ 30 días
(alcanzan 1000 velas). Los coeficientes viven en vol_model.json y se regeneran con
scripts/train_vol_forecaster.py. Inferencia en numpy puro: sin dependencias nuevas en el engine.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

HORIZON_H = 4
BARRIER = 1.5
MIN_BARS = 24 * 30 + 100
_MODEL_PATH = Path(__file__).with_name("vol_model.json")
_model: dict | None = None

D, W, M = 24, 168, 720


def _safe_log(x: pd.Series) -> pd.Series:
    return np.log(x.where(x > 0)).replace([np.inf, -np.inf], np.nan)


def _own_features(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l, v = df["close"], df["high"], df["low"], df["volume"]
    r = np.log(c).diff()
    a = r.abs()
    f = pd.DataFrame(index=df.index)
    vol_m = r.rolling(M).std()
    f["sigma_1h"] = vol_m                                             # no es entrada del modelo: escala del umbral
    f["lvr_24_30"] = _safe_log(r.rolling(D).std() / vol_m)            # volatilidad del último día vs el mes
    f["lvr_7d_30"] = _safe_log(r.rolling(W).std() / vol_m)
    f["labs_4_30"] = _safe_log(a.rolling(4).mean() / a.rolling(M).mean())   # actividad de las últimas 4h
    f["labs_1_30"] = _safe_log((a + 1e-9) / a.rolling(M).mean())
    f["lvolu_24_30"] = _safe_log(v.rolling(D).sum() / (v.rolling(M).sum() / 30))   # volumen del día vs el mes
    f["lvolu_4_30"] = _safe_log(v.rolling(4).sum() / (v.rolling(M).sum() / 180))
    f["lvolu_7d_30"] = _safe_log(v.rolling(W).sum() / (v.rolling(M).sum() * 7 / 30))
    rng = (h.rolling(D).max() - l.rolling(D).min()) / c
    f["lrange_24_14d"] = _safe_log(rng / rng.rolling(14 * D).mean())
    bbw = c.rolling(80).std() / c.rolling(80).mean()
    f["bbw_pct_30d"] = bbw.rolling(M).rank(pct=True)                  # percentil del ancho de bandas (bajo = comprimido)
    return f


def compute_features(df: pd.DataFrame, btc: pd.DataFrame | None = None) -> pd.DataFrame:
    """df / btc: velas de 1h CERRADAS con índice datetime UTC (hora de apertura) y columnas open/high/low/close/volume."""
    f = _own_features(df)
    b = _own_features(btc) if btc is not None else f
    for col in ("lvr_24_30", "labs_4_30", "lvolu_24_30"):
        f[f"btc_{col}"] = b[col].reindex(f.index)
    # el dato queda disponible al CIERRE de la vela (apertura + 1h): la estacionalidad usa esa hora
    hour = (f.index.hour + 1) % 24
    for k in (1, 2):
        f[f"hour_sin{k}"] = np.sin(2 * np.pi * k * hour / 24)
        f[f"hour_cos{k}"] = np.cos(2 * np.pi * k * hour / 24)
    f["weekend"] = (f.index.dayofweek >= 5).astype(float)
    return f


def load_model() -> dict:
    global _model
    if _model is None:
        _model = json.loads(_MODEL_PATH.read_text())
    return _model


def predict_proba(features: pd.DataFrame, model: dict | None = None) -> pd.Series:
    m = model or load_model()
    x = features[m["features"]].to_numpy(dtype=float)
    z = (x - np.array(m["mean"])) / np.array(m["std"])
    z = np.clip(np.nan_to_num(z, nan=0.0), -6, 6)          # dato faltante = valor medio; recorte de extremos
    logit = z @ np.array(m["coef"]) + m["intercept"]
    return pd.Series(1 / (1 + np.exp(-logit)), index=features.index)


@dataclass
class VolForecast:
    prob: float               # 0..1 probabilidad de movimiento grande en las próximas HORIZON_H horas
    move_pct: float           # tamaño que cuenta como "grande", en % del precio
    base_rate: float          # frecuencia histórica del evento (para comparar)
    as_of: pd.Timestamp       # cierre de la última vela usada
    drivers: dict             # observables legibles que explican el número

    @property
    def lift(self) -> float:
        return self.prob / self.base_rate if self.base_rate > 0 else float("nan")


def forecast(df: pd.DataFrame, btc: pd.DataFrame | None = None) -> VolForecast | None:
    """Pronóstico para el instante del último cierre. Devuelve None si no hay historia suficiente."""
    if df is None or len(df) < MIN_BARS:
        return None
    m = load_model()
    f = compute_features(df, btc)
    last = f.iloc[[-1]]
    if not np.isfinite(last["sigma_1h"].iloc[0]):
        return None
    p = float(predict_proba(last, m).iloc[0])
    sigma = float(last["sigma_1h"].iloc[0])
    row = last.iloc[0]
    return VolForecast(
        prob=p,
        move_pct=float((np.exp(BARRIER * sigma * np.sqrt(HORIZON_H)) - 1) * 100),
        base_rate=float(m["base_rate"]),
        as_of=f.index[-1] + pd.Timedelta(hours=1),
        drivers={
            "volatilidad_24h_vs_30d": round(float(np.exp(row["lvr_24_30"])), 2) if np.isfinite(row["lvr_24_30"]) else None,
            "volumen_24h_vs_30d": round(float(np.exp(row["lvolu_24_30"])), 2) if np.isfinite(row["lvolu_24_30"]) else None,
            "actividad_4h_vs_30d": round(float(np.exp(row["labs_4_30"])), 2) if np.isfinite(row["labs_4_30"]) else None,
            "btc_volatilidad_24h_vs_30d": round(float(np.exp(row["btc_lvr_24_30"])), 2) if np.isfinite(row["btc_lvr_24_30"]) else None,
        },
    )

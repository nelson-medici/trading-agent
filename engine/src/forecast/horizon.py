"""
Pronóstico de horizonte: distribución empírica del retorno futuro a 7, 30, 90 y 365 días,
condicionada al régimen de entrada (drawdown desde el máximo histórico y momentum de 30 días).

Es el "corazón" predictivo de largo plazo del sistema: todos los días registra, por activo y
horizonte, una predicción con probabilidad de subir, mediana e intervalo 80 %, ANTES de conocer el
resultado. El evaluador la califica al vencer (modo terminal: por dónde termina, no por el camino).
Con eso se construye el historial que permite medir calibración: si nuestros "70 %" aciertan el
70 % de las veces.

Método (deliberadamente simple y auditable; es el baseline que los modelos posteriores deben batir):
  1. Serie diaria de cierres (Yahoo, desde 2014 para BTC).
  2. Para cada día histórico t: régimen = (bucket de drawdown desde el máximo hasta t, signo del
     retorno de 30 días hasta t). Retorno futuro = close[t+h] / close[t].
  3. Para el régimen de hoy, la muestra son los días históricos del mismo régimen. Si hay menos de
     `min_n` días, se relaja a solo drawdown; si sigue faltando, se usa toda la historia.
  4. P(sube) = fracción de la muestra con retorno > 1; mediana e intervalo p10–p90.

Limitaciones que viajan con cada predicción (campo context): las ventanas se solapan, así que
`n` exagera la evidencia; `episodes` cuenta tramos contiguos del régimen, que es la cifra honesta.
La probabilidad NO está calibrada hasta que haya historial de predicciones calificadas.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np

HORIZONS_DAYS = (7, 30, 90, 365)
DD_BUCKETS = ((-1.0, -0.5, "dd>=50%"), (-0.5, -0.2, "dd 20-50%"), (-0.2, 0.01, "dd<20%"))


@dataclass
class HorizonForecast:
    horizon_days: int
    p_up: float
    median_mult: float
    p10_mult: float
    p90_mult: float
    n: int
    episodes: int
    conditioning: str
    regime: str

    def to_dict(self) -> dict:
        return asdict(self)


def _dd_bucket(dd: float) -> str:
    for lo, hi, name in DD_BUCKETS:
        if lo <= dd < hi:
            return name
    return "dd<20%"


def _episodes(mask: np.ndarray, gap: int = 30) -> int:
    idx = np.nonzero(mask)[0]
    if len(idx) == 0:
        return 0
    return 1 + int(np.sum(np.diff(idx) > gap))


def describe_regime(closes: np.ndarray) -> tuple[str, str]:
    """(bucket de drawdown, signo de momentum 30d) del último cierre."""
    ath = np.maximum.accumulate(closes)
    dd = closes[-1] / ath[-1] - 1
    mom = "mom+" if len(closes) > 30 and closes[-1] >= closes[-31] else "mom-"
    return _dd_bucket(float(dd)), mom


def forecast(closes: np.ndarray, horizons=HORIZONS_DAYS, min_n: int = 120) -> list[HorizonForecast]:
    """closes: cierres diarios ascendentes (≥ 2 años). Devuelve un pronóstico por horizonte."""
    closes = np.asarray(closes, dtype=float)
    closes = closes[closes > 0]
    if len(closes) < 400:
        return []
    ath = np.maximum.accumulate(closes)
    dd = closes / ath - 1
    mom_pos = np.zeros(len(closes), dtype=bool)
    mom_pos[30:] = closes[30:] >= closes[:-30]
    buckets = np.array([_dd_bucket(float(x)) for x in dd])
    today_bucket, today_mom = describe_regime(closes)
    today_mom_pos = today_mom == "mom+"

    out: list[HorizonForecast] = []
    for h in horizons:
        if len(closes) <= h + 60:
            continue
        fwd = closes[h:] / closes[:-h]
        b = buckets[:-h]
        m = mom_pos[:-h]
        candidates = [
            (f"{today_bucket} & {today_mom}", (b == today_bucket) & (m == today_mom_pos)),
            (today_bucket, b == today_bucket),
            ("incondicional", np.ones(len(fwd), dtype=bool)),
        ]
        for cond, mask in candidates:
            if mask.sum() >= min_n:
                break
        sample = fwd[mask]
        out.append(HorizonForecast(
            horizon_days=h,
            p_up=float(np.mean(sample > 1)),
            median_mult=float(np.median(sample)),
            p10_mult=float(np.percentile(sample, 10)),
            p90_mult=float(np.percentile(sample, 90)),
            n=int(mask.sum()),
            episodes=_episodes(mask),
            conditioning=cond,
            regime=f"{today_bucket} & {today_mom}",
        ))
    return out

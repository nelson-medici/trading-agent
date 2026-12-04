"""
Triple Barrier Labeling (López de Prado, Advances in Financial Machine Learning, Ch. 3).

En vez de etiquetar "subió/bajó", define éxito como:
  - Tocó el target de ganancia ANTES del stop y antes del vencimiento → +1
  - Tocó el stop ANTES del target y antes del vencimiento → -1
  - Vencimiento sin tocar ninguno → 0

Parámetros:
  - pt_sl: ratio target/stop (ej: 2.0 = target es 2x el stop)
  - max_holding: máximo de barras que dura la operación
  - vol_lookback: ventana para estimar volatilidad (ATR o std de retornos)

Uso: reemplaza el etiquetado binario del scoring para medir si una señal
genera operaciones rentables con riesgo controlado.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def triple_barrier_labels(
    close: pd.Series,
    vol: pd.Series | None = None,
    pt_sl: tuple[float, float] = (1.0, 1.0),
    max_holding: int = 10,
    vol_lookback: int = 20,
    min_vol: float = 1e-6,
) -> pd.DataFrame:
    """
    Genera etiquetas triple barrier para cada barra de close.

    Args:
        close: serie de precios de cierre con índice datetime o int
        vol: volatilidad estimada (si None, usa std de retornos log)
        pt_sl: (multiplicador_target, multiplicador_stop) sobre la volatilidad
        max_holding: barras máximas de holding
        vol_lookback: ventana para calcular volatilidad si vol es None
        min_vol: piso de volatilidad para evitar divisiones por cero

    Returns:
        DataFrame con columnas:
        - barrier_label: +1 (target), -1 (stop), 0 (timeout)
        - barrier_return: retorno al momento de salida
        - barrier_bars: barras hasta la salida
        - barrier_exit: "target", "stop", "timeout"
    """
    if vol is None:
        log_ret = np.log(close / close.shift(1))
        vol = log_ret.rolling(vol_lookback).std().clip(lower=min_vol)

    c = close.values
    v = vol.values
    n = len(c)

    labels = np.zeros(n, dtype=int)
    returns = np.full(n, np.nan)
    bars = np.zeros(n, dtype=int)
    exits = np.empty(n, dtype=object)
    exits[:] = ""

    for i in range(n):
        if np.isnan(v[i]) or v[i] < min_vol:
            labels[i] = 0
            exits[i] = "insufficient_data"
            continue

        target = c[i] * (1 + pt_sl[0] * v[i])
        stop = c[i] * (1 - pt_sl[1] * v[i])
        end = min(i + max_holding, n - 1)

        hit = "timeout"
        exit_bar = end
        for j in range(i + 1, end + 1):
            if c[j] >= target:
                hit = "target"
                exit_bar = j
                break
            if c[j] <= stop:
                hit = "stop"
                exit_bar = j
                break

        ret = c[exit_bar] / c[i] - 1
        returns[i] = ret
        bars[i] = exit_bar - i
        exits[i] = hit

        if hit == "target":
            labels[i] = 1
        elif hit == "stop":
            labels[i] = -1
        else:
            labels[i] = 0

    return pd.DataFrame({
        "barrier_label": labels,
        "barrier_return": returns,
        "barrier_bars": bars,
        "barrier_exit": exits,
    }, index=close.index)


def meta_labels(
    primary_signal: pd.Series,
    close: pd.Series,
    vol: pd.Series | None = None,
    pt_sl: tuple[float, float] = (1.0, 1.0),
    max_holding: int = 10,
) -> pd.DataFrame:
    """
    Meta-labeling: dado un modelo primario que genera señales (1=long, -1=short, 0=no trade),
    etiqueta si la señal fue correcta o no usando triple barrier.

    El meta-modelo aprende CUÁNDO operar, no la dirección.

    Returns:
        DataFrame con barrier labels solo para las barras donde primary_signal != 0,
        más columna 'meta_label' (1=la señal fue rentable, 0=no).
    """
    tb = triple_barrier_labels(close, vol, pt_sl, max_holding)
    mask = primary_signal != 0
    result = tb[mask].copy()

    # Para shorts, invertir el retorno
    short_mask = primary_signal[mask] == -1
    result.loc[short_mask, "barrier_return"] = -result.loc[short_mask, "barrier_return"]
    result.loc[short_mask, "barrier_label"] = -result.loc[short_mask, "barrier_label"]

    result["meta_label"] = (result["barrier_label"] == 1).astype(int)
    return result

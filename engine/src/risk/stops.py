"""Cálculo de stops y targets basados en ATR."""

# Versión de los niveles guardados en predictions.context. v1 (sin marca): redondeados a 2 decimales.
LEVELS_VERSION = 2


def compute_stop_target(
    entry_price: float,
    atr: float,
    side: str = "LONG",
    stop_multiplier: float = 2.0,
    target_multiplier: float = 4.0,
) -> tuple[float, float]:
    if side.upper() == "LONG":
        stop = entry_price - stop_multiplier * atr
        target = entry_price + target_multiplier * atr
    else:
        stop = entry_price + stop_multiplier * atr
        target = entry_price - target_multiplier * atr
    # Sin redondear: a 2 decimales, en monedas de menos de 1 USD el stop quedaba en 0 o del lado equivocado del
    # precio, y el evaluador calificaba la predicción por ese nivel (docs/niveles-prediccion-v2.md).
    return stop, target


def compute_rr_ratio(entry: float, stop: float, target: float) -> float:
    risk = abs(entry - stop)
    reward = abs(target - entry)
    # 6 decimales: evita que un ratio exacto (4 ATR / 2 ATR) dé 1,9999… y falle el umbral >= 2.
    return round(reward / risk, 6) if risk > 0 else 0.0

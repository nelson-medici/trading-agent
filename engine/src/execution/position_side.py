"""Lado de una posición. El campo `positions.side` es la fuente de verdad.

Antes el motor deducía el lado de `stop_price > entry_price`. Tras un take-profit parcial el trailing stop de un LONG
ganador sube por encima de la entrada y la posición pasaba a tratarse como SHORT: se cerraba al instante y el trade se
registraba con PnL invertido (simétrico para un SHORT cuyo trailing baja de la entrada). La heurística queda solo como
respaldo para filas sin lado.
"""


def stop_heuristic_short(entry, stop) -> bool:
    try:
        return float(stop or 0) > float(entry or 0) > 0
    except (TypeError, ValueError):
        return False


def position_is_short(pos: dict) -> bool:
    side = str(pos.get("side") or "").strip().upper()
    if side in ("LONG", "SHORT"):
        return side == "SHORT"
    return stop_heuristic_short(pos.get("entry_price"), pos.get("stop_price"))

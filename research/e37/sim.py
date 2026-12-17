"""Simulación determinística de una señal sobre velas 1m (E37). Retornos sin apalancamiento, en fracción."""
from __future__ import annotations

TAKER = 0.0005
MAKER = 0.0002
FUNDING_8H = 0.0001
FILL_THROUGH = 0.001        # la orden límite llena solo si el precio la atraviesa 0,1 %
FILL_WINDOW_MIN = 24 * 60   # validez de la orden límite de entrada
TRIGGER_WINDOW_H = 7 * 24   # validez del gatillo condicional
HORIZON_MIN = 14 * 24 * 60  # cierre forzado
MAX_GAP_MS = 6 * 3600_000   # hueco de datos que invalida la simulación
MIN = 60_000
def tf_ms(tf: str) -> int:
    n, u = int(tf[:-1]), tf[-1].lower()
    return n * {"h": 3600_000, "d": 86400_000, "w": 7 * 86400_000}[u]


def slip(symbol: str) -> float:
    return 0.0002 if symbol.startswith(("BTC", "ETH")) else 0.0005


def tf_boundary(t_close_ms: int, tf: str) -> bool:
    """¿El minuto que cierra en t_close_ms cierra también una vela de la temporalidad tf (UTC)?"""
    if tf.endswith("w") and tf != "1w":
        return (t_close_ms - 4 * 86400_000) % tf_ms(tf) == 0
    if tf == "1w":  # semana Binance: lunes 00:00 UTC; 1970-01-01 fue jueves
        return (t_close_ms - 4 * 86400_000) % (7 * 86400_000) == 0
    if tf == "1M":
        from datetime import datetime, timezone
        d = datetime.fromtimestamp(t_close_ms / 1000, tz=timezone.utc)
        return d.day == 1 and d.hour == 0 and d.minute == 0
    return t_close_ms % tf_ms(tf) == 0  # velas alineadas a la época UTC (como Binance para h y 1d)


def _tf_close_beyond(cd, k: int, tf: str, side: int, stop: float) -> bool:
    t_close = cd.t[k] + MIN
    if not tf_boundary(t_close, tf):
        return False
    return cd.c[k] < stop if side > 0 else cd.c[k] > stop


def run_position(cd, symbol: str, side: int, fill_idx: int, entry_px: float, fee_in: float, tps: list[float],
                 weights: list[float], stop: float | None, stop_tf: str | None, tp_from_same_candle: bool) -> dict:
    """Gestiona la posición desde la vela de llenado. Devuelve status 'closed' o 'pending'."""
    sl = slip(symbol)
    open_tr = list(range(len(tps)))
    exits: dict[int, tuple] = {}
    k = fill_idx
    while k < len(cd) and open_tr:
        if k > fill_idx and cd.t[k] - cd.t[k - 1] > MAX_GAP_MS:
            return {"status": "data_gap", "why": "hueco en velas durante la posición"}
        # 1) stop primero (conservador)
        hit_stop = False
        if stop is not None:
            if stop_tf is None:
                if (side > 0 and cd.l[k] <= stop) or (side < 0 and cd.h[k] >= stop):
                    px = min(stop, cd.o[k]) if side > 0 else max(stop, cd.o[k])
                    hit_stop = True
            elif _tf_close_beyond(cd, k, stop_tf, side, stop):
                px = cd.c[k]
                hit_stop = True
        if hit_stop:
            for j in open_tr:
                exits[j] = (px * (1 - side * sl), TAKER, k, "stop")
            open_tr = []
            break
        # 2) objetivos
        if k > fill_idx or tp_from_same_candle:
            for j in list(open_tr):
                if (side > 0 and cd.h[k] >= tps[j]) or (side < 0 and cd.l[k] <= tps[j]):
                    exits[j] = (tps[j], MAKER, k, "tp")
                    open_tr.remove(j)
        # 3) horizonte
        if open_tr and cd.t[k] - cd.t[fill_idx] >= HORIZON_MIN * MIN:
            for j in open_tr:
                exits[j] = (cd.c[k] * (1 - side * sl), TAKER, k, "horizon")
            open_tr = []
            break
        k += 1
    if open_tr:
        return {"status": "pending"}
    ret = 0.0
    last_k = max(e[2] for e in exits.values())
    for j, (px, fee_out, kk, _r) in exits.items():
        held_h = (cd.t[kk] + MIN - cd.t[fill_idx]) / 3600_000
        funding = FUNDING_8H * (int(held_h // 8))
        r = side * (px / entry_px - 1) - fee_in - fee_out - funding
        ret += weights[j] * r
    tp1_hit = exits[0][3] == "tp"
    return {"status": "closed", "ret": ret, "tp1_hit": tp1_hit, "exit_t": cd.t[last_k] + MIN,
            "fill_t": cd.t[fill_idx], "entry_px": entry_px, "fee_in": fee_in,
            "entry_raw": entry_px if fee_in == MAKER else entry_px / (1 + side * slip(symbol)),
            "reasons": sorted({e[3] for e in exits.values()})}


def policy_tps(sig: dict, policy: str) -> tuple[list[float], list[float]]:
    tps = sig["targets"]
    if policy == "P1":
        return tps[:1], [1.0]
    n = len(tps)
    return tps, [1.0 / n] * n


def simulate_fixed(sig: dict, cd, t0_ms: int, policy: str) -> dict:
    side = 1 if sig["side"] == "long" else -1
    sym, sl = sig["symbol"], slip(sig["symbol"])
    i0 = cd.index_at_or_after((t0_ms // MIN + 1) * MIN)
    if i0 is None:
        return {"status": "pending"}
    tps, w = policy_tps(sig, policy)
    stop = sig.get("stop")
    o = cd.o[i0]
    zone_edge = sig["entry_hi"] if side > 0 else sig["entry_lo"]
    if (side > 0 and o <= zone_edge) or (side < 0 and o >= zone_edge):
        if stop is not None and ((side > 0 and o <= stop) or (side < 0 and o >= stop)):
            return {"status": "not_filled", "why": "precio ya pasó el stop"}
        if (side > 0 and o >= tps[0]) or (side < 0 and o <= tps[0]):
            return {"status": "not_filled", "why": "precio ya en objetivo"}
        return run_position(cd, sym, side, i0, o * (1 + side * sl), TAKER, tps, w, stop, None, True)
    L = zone_edge
    for k in range(i0, len(cd)):
        if cd.t[k] - cd.t[i0] >= FILL_WINDOW_MIN * MIN:
            return {"status": "not_filled", "why": "orden límite vencida"}
        if (side > 0 and cd.h[k] >= tps[0]) or (side < 0 and cd.l[k] <= tps[0]):
            if not ((side > 0 and cd.l[k] <= L * (1 - FILL_THROUGH)) or (side < 0 and cd.h[k] >= L * (1 + FILL_THROUGH))):
                return {"status": "not_filled", "why": "llegó al objetivo sin llenar"}
        if (side > 0 and cd.l[k] <= L * (1 - FILL_THROUGH)) or (side < 0 and cd.h[k] >= L * (1 + FILL_THROUGH)):
            return run_position(cd, sym, side, k, L, MAKER, tps, w, stop, None, False)
    return {"status": "pending"}


def simulate_conditional(sig: dict, cd, t0_ms: int) -> dict:
    side = 1 if sig["side"] == "long" else -1
    sym, sl = sig["symbol"], slip(sig["symbol"])
    tps, w = sig["targets"], [1.0]
    stop, tf, trig = sig["stop"], sig.get("stop_tf") or "1d", sig.get("trigger")
    i0 = cd.index_at_or_after((t0_ms // MIN + 1) * MIN)
    if i0 is None:
        return {"status": "pending"}
    entry_idx = None
    if trig is None:
        entry_idx = i0
    else:
        for k in range(i0, len(cd)):
            if cd.t[k] - cd.t[i0] >= TRIGGER_WINDOW_H * 3600_000:
                return {"status": "not_filled", "why": "gatillo no se activó en 7 días"}
            if (side > 0 and cd.h[k] >= tps[0]) or (side < 0 and cd.l[k] <= tps[0]):
                return {"status": "not_filled", "why": "llegó al objetivo antes del gatillo"}
            t_close = cd.t[k] + MIN
            if tf_boundary(t_close, sig.get("trigger_tf") or "1h"):
                if (side > 0 and cd.c[k] < stop) or (side < 0 and cd.c[k] > stop):
                    return {"status": "not_filled", "why": "invalidado antes del gatillo"}
                if (side > 0 and cd.c[k] > trig) or (side < 0 and cd.c[k] < trig):
                    entry_idx = k + 1
                    break
        if entry_idx is None or entry_idx >= len(cd):
            return {"status": "pending"}
    o = cd.o[entry_idx]
    if (side > 0 and o <= stop) or (side < 0 and o >= stop):
        return {"status": "not_filled", "why": "precio ya pasó la invalidación"}
    if (side > 0 and o >= tps[0]) or (side < 0 and o <= tps[0]):
        return {"status": "not_filled", "why": "precio ya en objetivo"}
    return run_position(cd, sym, side, entry_idx, o * (1 + side * sl), TAKER, tps, w, stop, tf, True)


def placebo(sig: dict, cd, entry_raw: float, start_idx: int, policy: str, maker_entry: bool = False) -> dict:
    """Entrada en start_idx (a la apertura) con los mismos niveles relativos y el mismo tipo de costo de entrada que la señal."""
    side = 1 if sig["side"] == "long" else -1
    o = cd.o[start_idx]
    f = o / entry_raw
    tps, w = (sig["targets"], [1.0]) if sig["kind"] == "conditional" else policy_tps(sig, policy)
    tps = [x * f for x in tps]
    stop = sig.get("stop")
    stop = stop * f if stop is not None else None
    tf = sig.get("stop_tf") if sig["kind"] == "conditional" else None
    if maker_entry:
        return run_position(cd, sig["symbol"], side, start_idx, o, MAKER, tps, w, stop, tf, True)
    return run_position(cd, sig["symbol"], side, start_idx, o * (1 + side * slip(sig["symbol"])), TAKER, tps, w, stop, tf, True)

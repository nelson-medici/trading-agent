"""
Order Flow Analysis para scalping.

Analiza el order book en tiempo real para confirmar/rechazar señales:
1. Bid/Ask imbalance — ¿quién tiene más presión, compradores o vendedores?
2. Wall detection — ¿hay una pared de liquidez grande cerca?
3. Spread analysis — ¿el spread es normal o se amplió (señal de riesgo)?
4. Depth ratio — ¿cuánta liquidez hay en cada lado?

Se usa como CONFIRMACIÓN, no como señal primaria. El flujo es:
  Vela de 1m detecta señal → orderflow confirma → entrada
"""
from dataclasses import dataclass
import numpy as np
import structlog

log = structlog.get_logger()


@dataclass
class OrderFlowSignal:
    """Resultado del análisis de order flow."""
    confirms: bool          # ¿confirma la dirección propuesta?
    strength: float         # 0-1, fuerza de la confirmación
    bid_pressure: float     # ratio bid_volume / total_volume
    ask_pressure: float     # ratio ask_volume / total_volume
    imbalance: float        # -1 (todo asks) a +1 (todo bids)
    spread_pct: float       # spread actual como % del precio
    nearest_wall: dict | None  # {side: "bid"|"ask", price: float, size: float, distance_pct: float}
    details: str


def analyze_orderbook(orderbook: dict, direction: str = "long",
                      price: float = 0, atr: float = 0) -> OrderFlowSignal:
    """
    Analiza el order book para confirmar/rechazar una entrada.

    Args:
        orderbook: dict con 'bids' y 'asks' (formato CCXT)
        direction: "long" o "short"
        price: precio actual
        atr: ATR para contextualizar distancias
    """
    bids = orderbook.get("bids", [])
    asks = orderbook.get("asks", [])

    if not bids or not asks:
        return OrderFlowSignal(
            confirms=False, strength=0, bid_pressure=0.5, ask_pressure=0.5,
            imbalance=0, spread_pct=0, nearest_wall=None,
            details="Order book vacío"
        )

    best_bid = bids[0][0]
    best_ask = asks[0][0]
    mid = (best_bid + best_ask) / 2
    spread_pct = (best_ask - best_bid) / mid if mid > 0 else 0

    # 1. Volume imbalance en los primeros N niveles
    levels = min(10, len(bids), len(asks))
    bid_volume = sum(bids[i][1] for i in range(levels))
    ask_volume = sum(asks[i][1] for i in range(levels))
    total_vol = bid_volume + ask_volume

    if total_vol == 0:
        return OrderFlowSignal(
            confirms=False, strength=0, bid_pressure=0.5, ask_pressure=0.5,
            imbalance=0, spread_pct=spread_pct, nearest_wall=None,
            details="Sin volumen en order book"
        )

    bid_pressure = bid_volume / total_vol
    ask_pressure = ask_volume / total_vol
    imbalance = (bid_volume - ask_volume) / total_vol  # -1 to +1

    # 2. Detectar paredes (niveles con volumen > 3× el promedio)
    all_levels = [(b[0], b[1], "bid") for b in bids[:levels]] + \
                 [(a[0], a[1], "ask") for a in asks[:levels]]
    avg_size = np.mean([l[1] for l in all_levels]) if all_levels else 0
    wall_threshold = avg_size * 3

    nearest_wall = None
    for price_level, size, side in all_levels:
        if size >= wall_threshold:
            dist_pct = abs(price_level - mid) / mid if mid > 0 else 0
            if nearest_wall is None or dist_pct < nearest_wall["distance_pct"]:
                nearest_wall = {
                    "side": side,
                    "price": price_level,
                    "size": size,
                    "size_ratio": size / avg_size if avg_size > 0 else 0,
                    "distance_pct": dist_pct,
                }

    # 3. Evaluar confirmación según dirección
    if direction == "long":
        # Para LONG queremos: más bids que asks (soporte compradores)
        confirms = imbalance > 0.1  # al menos 10% más bids
        # Bonificación si hay pared de bids cerca (soporte)
        wall_bonus = 0
        if nearest_wall and nearest_wall["side"] == "bid" and nearest_wall["distance_pct"] < 0.005:
            wall_bonus = 0.15  # pared de compra cerca = bueno para long
            confirms = True
        # Penalización si hay pared de asks cerca (resistencia)
        if nearest_wall and nearest_wall["side"] == "ask" and nearest_wall["distance_pct"] < 0.003:
            wall_bonus = -0.2  # pared de venta cerca = malo para long
            if imbalance < 0.2:
                confirms = False

        strength = max(0, min(1, 0.5 + imbalance * 0.5 + wall_bonus))

    else:  # short
        # Para SHORT queremos: más asks que bids (presión vendedora)
        confirms = imbalance < -0.1
        wall_bonus = 0
        if nearest_wall and nearest_wall["side"] == "ask" and nearest_wall["distance_pct"] < 0.005:
            wall_bonus = 0.15
            confirms = True
        if nearest_wall and nearest_wall["side"] == "bid" and nearest_wall["distance_pct"] < 0.003:
            wall_bonus = -0.2
            if imbalance > -0.2:
                confirms = False

        strength = max(0, min(1, 0.5 - imbalance * 0.5 + wall_bonus))

    # 4. Spread check: si el spread es muy alto, señal de riesgo
    if spread_pct > 0.002:  # >0.2% spread = ilíquido
        confirms = False
        strength *= 0.5

    # Build details
    parts = []
    parts.append(f"imbalance {'compradores' if imbalance > 0 else 'vendedores'} {abs(imbalance)*100:.0f}%")
    parts.append(f"spread {spread_pct*100:.3f}%")
    if nearest_wall:
        parts.append(f"pared de {'compra' if nearest_wall['side'] == 'bid' else 'venta'} a {nearest_wall['distance_pct']*100:.2f}% ({nearest_wall['size_ratio']:.1f}× promedio)")

    return OrderFlowSignal(
        confirms=confirms,
        strength=strength,
        bid_pressure=bid_pressure,
        ask_pressure=ask_pressure,
        imbalance=imbalance,
        spread_pct=spread_pct,
        nearest_wall=nearest_wall,
        details=" · ".join(parts),
    )


def compute_tick_momentum(prices: list[float], timestamps: list[float] | None = None) -> dict:
    """
    Mide el momentum intra-vela usando ticks recientes.

    Args:
        prices: lista de precios recientes (cada tick/15s)
        timestamps: timestamps correspondientes (opcional)

    Returns:
        dict con velocity, acceleration, direction
    """
    if len(prices) < 3:
        return {"velocity": 0, "acceleration": 0, "direction": "flat", "strength": 0}

    # Velocity: cambio por tick
    deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
    velocity = np.mean(deltas[-3:])  # últimos 3 ticks

    # Acceleration: cambio de velocity
    if len(deltas) >= 4:
        vel_early = np.mean(deltas[:len(deltas)//2])
        vel_late = np.mean(deltas[len(deltas)//2:])
        acceleration = vel_late - vel_early
    else:
        acceleration = 0

    # Direction
    avg_price = np.mean(prices)
    if avg_price == 0:
        return {"velocity": 0, "acceleration": 0, "direction": "flat", "strength": 0}

    velocity_pct = velocity / avg_price

    if velocity_pct > 0.0001:
        direction = "up"
    elif velocity_pct < -0.0001:
        direction = "down"
    else:
        direction = "flat"

    # Strength: 0-1 based on consistency
    positive_ticks = sum(1 for d in deltas[-5:] if d > 0)
    negative_ticks = sum(1 for d in deltas[-5:] if d < 0)
    consistency = max(positive_ticks, negative_ticks) / max(1, len(deltas[-5:]))

    return {
        "velocity": velocity,
        "velocity_pct": velocity_pct,
        "acceleration": acceleration,
        "direction": direction,
        "strength": consistency,
        "ticks_up": positive_ticks,
        "ticks_down": negative_ticks,
    }

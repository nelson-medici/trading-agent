"""
Binance Futures Data — datos derivados para confirmar señales de scalping.

Endpoints usados (fapi.binance.com):
  - Taker Buy/Sell Volume: presión de mercado en tiempo real
  - Long/Short Ratio: posicionamiento global
  - Open Interest: crecimiento/contracción de contratos
  - Funding Rate: quién paga a quién
  - Mark Price + Funding: datos actuales

Estos datos son GRATUITOS y no requieren cuenta de futuros.
Se usan como CONFIRMACIÓN, no como señal primaria.
"""
import aiohttp
import structlog
from datetime import datetime, timezone

log = structlog.get_logger()

BASE_URL = "https://fapi.binance.com"


def _symbol_futures(symbol: str) -> str:
    """Convierte 'BTC/USDT' → 'BTCUSDT' para la API de futuros."""
    return symbol.replace("/", "")


async def _get(path: str, params: dict) -> dict | list | None:
    """HTTP GET a Binance Futures API."""
    url = f"{BASE_URL}{path}"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    return await resp.json()
                else:
                    text = await resp.text()
                    log.warning("binance_futures_api_error", path=path, status=resp.status, body=text[:200])
                    return None
    except Exception as e:
        log.warning("binance_futures_request_failed", path=path, error=str(e))
        return None


async def get_funding_rate(symbol: str) -> dict | None:
    """
    Obtiene funding rate actual y estimado.
    Returns: {funding_rate, next_funding_time, mark_price, index_price}
    """
    data = await _get("/fapi/v1/premiumIndex", {"symbol": _symbol_futures(symbol)})
    if not data:
        return None

    return {
        "funding_rate": float(data.get("lastFundingRate", 0)),
        "mark_price": float(data.get("markPrice", 0)),
        "index_price": float(data.get("indexPrice", 0)),
        "next_funding_time": data.get("nextFundingTime"),
        "interest_rate": float(data.get("interestRate", 0)),
    }


async def get_open_interest(symbol: str) -> float | None:
    """Retorna el open interest actual en contratos."""
    data = await _get("/fapi/v1/openInterest", {"symbol": _symbol_futures(symbol)})
    if not data:
        return None
    return float(data.get("openInterest", 0))


async def get_long_short_ratio(symbol: str, period: str = "5m") -> dict | None:
    """
    Ratio global de cuentas long vs short.
    period: 5m, 15m, 30m, 1h, 2h, 4h, 6h, 12h, 1d
    Returns: {long_short_ratio, long_account_pct, short_account_pct}
    """
    data = await _get("/futures/data/globalLongShortAccountRatio", {
        "symbol": _symbol_futures(symbol),
        "period": period,
        "limit": 1,
    })
    if not data or len(data) == 0:
        return None

    latest = data[0]
    return {
        "long_short_ratio": float(latest.get("longShortRatio", 1)),
        "long_account_pct": float(latest.get("longAccount", 0.5)),
        "short_account_pct": float(latest.get("shortAccount", 0.5)),
        "timestamp": latest.get("timestamp"),
    }


async def get_taker_volume(symbol: str, period: str = "5m") -> dict | None:
    """
    Volumen de takers (compradores vs vendedores agresivos).
    Este es el dato MÁS valioso para scalping — muestra quién está
    ejecutando market orders.

    period: 5m, 15m, 30m, 1h, 2h, 4h, 6h, 12h, 1d
    Returns: {buy_sell_ratio, buy_vol, sell_vol, net_pressure}
    """
    data = await _get("/futures/data/takerlongshortRatio", {
        "symbol": _symbol_futures(symbol),
        "period": period,
        "limit": 3,  # últimos 3 períodos para ver tendencia
    })
    if not data or len(data) == 0:
        return None

    latest = data[0]
    buy_vol = float(latest.get("buyVol", 0))
    sell_vol = float(latest.get("sellVol", 0))
    total = buy_vol + sell_vol

    result = {
        "buy_sell_ratio": float(latest.get("buySellRatio", 1)),
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "net_pressure": (buy_vol - sell_vol) / total if total > 0 else 0,
        "timestamp": latest.get("timestamp"),
    }

    # Trend: compare with previous periods
    if len(data) >= 2:
        prev_ratio = float(data[1].get("buySellRatio", 1))
        result["ratio_trend"] = "increasing" if result["buy_sell_ratio"] > prev_ratio else "decreasing"
        result["prev_ratio"] = prev_ratio
    if len(data) >= 3:
        result["ratio_3_periods"] = [float(d.get("buySellRatio", 1)) for d in data]

    return result


async def get_top_trader_ratio(symbol: str, period: str = "5m") -> dict | None:
    """
    Ratio long/short de los top traders (20% más grandes).
    Los top traders suelen estar en el lado correcto.
    """
    data = await _get("/futures/data/topLongShortPositionRatio", {
        "symbol": _symbol_futures(symbol),
        "period": period,
        "limit": 1,
    })
    if not data or len(data) == 0:
        return None

    latest = data[0]
    return {
        "long_short_ratio": float(latest.get("longShortRatio", 1)),
        "long_account_pct": float(latest.get("longAccount", 0.5)),
        "short_account_pct": float(latest.get("shortAccount", 0.5)),
        "timestamp": latest.get("timestamp"),
    }


async def get_market_pulse(symbol: str) -> dict:
    """
    Resumen completo del pulso del mercado para un símbolo.
    Combina todos los datos derivados en una sola lectura.

    Returns dict con:
      - bias: "bullish" / "bearish" / "neutral"
      - strength: 0-100
      - details: texto legible
      - raw: datos crudos
    """
    # Fetch all in parallel (would be better with asyncio.gather but keeping simple)
    funding = await get_funding_rate(symbol)
    taker = await get_taker_volume(symbol, "5m")
    ls_ratio = await get_long_short_ratio(symbol, "5m")
    top_trader = await get_top_trader_ratio(symbol, "5m")

    score = 0  # -100 (extreme bearish) to +100 (extreme bullish)
    details = []

    # 1. Taker volume (peso 40%)
    if taker:
        net = taker["net_pressure"]
        if net > 0.1:
            score += 40
            details.append(f"Takers comprando: ratio {taker['buy_sell_ratio']:.2f}")
        elif net < -0.1:
            score -= 40
            details.append(f"Takers vendiendo: ratio {taker['buy_sell_ratio']:.2f}")
        else:
            details.append(f"Taker flow equilibrado: {taker['buy_sell_ratio']:.2f}")

    # 2. Top trader positioning (peso 30%)
    if top_trader:
        ratio = top_trader["long_short_ratio"]
        if ratio > 1.3:
            score += 30
            details.append(f"Top traders LONG: ratio {ratio:.2f}")
        elif ratio < 0.7:
            score -= 30
            details.append(f"Top traders SHORT: ratio {ratio:.2f}")
        else:
            details.append(f"Top traders neutral: {ratio:.2f}")

    # 3. Funding rate (peso 15%)
    if funding:
        fr = funding["funding_rate"]
        if fr > 0.0005:  # > 0.05% = longs pagando bastante
            score -= 15  # contrarian: muchos longs = posible corrección
            details.append(f"Funding alto +{fr*100:.3f}% (longs sobreextendidos)")
        elif fr < -0.0003:
            score += 15  # shorts pagando = posible short squeeze
            details.append(f"Funding negativo {fr*100:.3f}% (posible short squeeze)")

    # 4. Global L/S ratio (peso 15%)
    if ls_ratio:
        ratio = ls_ratio["long_short_ratio"]
        if ratio > 1.5:
            score -= 15  # contrarian: demasiados longs
            details.append(f"Crowd LONG: ratio {ratio:.2f} (contrarian bearish)")
        elif ratio < 0.6:
            score += 15  # crowd short, contrarian bullish
            details.append(f"Crowd SHORT: ratio {ratio:.2f} (contrarian bullish)")

    # Determine bias
    if score >= 25:
        bias = "bullish"
    elif score <= -25:
        bias = "bearish"
    else:
        bias = "neutral"

    strength = min(100, abs(score))

    return {
        "bias": bias,
        "strength": strength,
        "score": score,
        "details": " · ".join(details) if details else "Sin datos de derivados",
        "raw": {
            "funding": funding,
            "taker": taker,
            "long_short": ls_ratio,
            "top_trader": top_trader,
        },
    }

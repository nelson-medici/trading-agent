"""
Ejecución unificada de decisiones: paper, testnet y real, por clase de activo.

Flujo:
  1. Deduce la clase de activo del símbolo y pide ese broker al factory
     (cripto: execution.broker; acciones: execution.equities_broker)
  2. Envía la orden (paper simula; los demás van al broker)
  3. Registra orden y posición y actualiza la decisión
"""
import uuid
from datetime import datetime, timezone
import structlog
from src.core.db import get_db
from src.execution.factory import get_broker, is_live, is_paper, current_mode, asset_class_of

log = structlog.get_logger()

_db_cfg = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


DEFAULT_PAPER_SLIPPAGE = 0.0005   # config execution.broker.slippage_pct (5 bps por lado)


def paper_slippage(cfg) -> float:
    """Slippage por lado del simulador interno, de `execution.broker.slippage_pct`. Acotado a [0, 1 %]."""
    try:
        bc = cfg.get("execution.broker", {}) if cfg is not None else {}
        v = float((bc or {}).get("slippage_pct", DEFAULT_PAPER_SLIPPAGE))
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_PAPER_SLIPPAGE
    return min(max(v, 0.0), 0.01)


def paper_fill_price(price: float, side: str, slippage: float) -> float:
    """Precio de llenado simulado: la compra paga más y la venta cobra menos."""
    return price * (1 + slippage) if side == "BUY" else price * (1 - slippage)


def _is_short(entry, stop) -> bool:
    """Misma regla que _close_paper_position en jobs: stop por encima de la entrada = SHORT."""
    try:
        return float(stop or 0) > float(entry or 0) > 0
    except (TypeError, ValueError):
        return False


async def _kill_active(db) -> bool:
    """El kill switch bloquea entradas en TODOS los modos (paper, testnet y real). Antes solo en real."""
    kill = await db.select("kill_switch", filters={"id": 1})
    return bool(kill and kill[0].get("active"))


async def _config(db_config):
    """Config de ejecución: la que pasen, o la de Supabase (se lee una vez y se refresca por llamada)."""
    if db_config is not None:
        return db_config
    global _db_cfg
    if _db_cfg is None:
        from src.core.config import DBConfig
        _db_cfg = DBConfig(get_db())
    try:
        await _db_cfg.refresh()
    except Exception as e:
        log.warning("exec_config_refresh_failed", error=str(e))
    return _db_cfg


async def execute_decision(decision: dict, pool_name: str, db_config: dict | None = None) -> dict | None:
    """Ejecuta una decisión de compra. Devuelve la orden registrada, o None si falló."""
    db = get_db()
    symbol = decision["symbol"]
    ac = asset_class_of(symbol)
    cfg = await _config(db_config)
    broker = await get_broker(cfg, asset_class=ac)
    mode = current_mode(ac)

    size = float(decision["size_units"])
    price = float(decision["entry_price"])
    notional = float(decision["notional_usd"])

    log.info("executing_decision", mode=mode, pool=pool_name, symbol=symbol,
             size=size, price=price, notional=notional)

    try:
        if await _kill_active(db):
            log.warning("execution_blocked_kill_switch", symbol=symbol, mode=mode)
            await db.update("decisions", {"status": "blocked", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
            return None

        order_id = str(uuid.uuid4())

        if is_paper(ac):
            # Un SHORT (action SELL, o stop sobre la entrada como lo detecta jobs) entra vendiendo: cobra menos.
            short = decision.get("action") == "SELL" or _is_short(price, decision.get("stop_price"))
            fill_px = paper_fill_price(price, "SELL" if short else "BUY", paper_slippage(cfg))
            commission = size * fill_px * 0.001
            fill_result = {
                "broker_id": f"paper_{uuid.uuid4().hex[:12]}",
                "state": "FILLED", "filled_units": size, "avg_fill_price": fill_px, "commission": commission,
            }
        else:
            fill_result = await broker.place_order(
                client_order_id=order_id, symbol=symbol, side="BUY", size=size,
                limit_price=price if ac == "crypto" else None,
            )
            if fill_result.get("state") not in ("FILLED", "SUBMITTED"):
                log.error("order_not_filled", mode=mode, symbol=symbol,
                          state=fill_result.get("state"), error=fill_result.get("error"))
                await db.update("decisions", {"status": "failed", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
                return None
            commission = float(fill_result.get("commission") or 0)
            if fill_result.get("state") == "SUBMITTED":
                log.info("order_pending_fill", mode=mode, symbol=symbol, broker_id=fill_result.get("broker_id"))

        filled_units = float(fill_result.get("filled_units") or size)
        actual_price = float(fill_result.get("avg_fill_price") or price)

        order = {
            "id": order_id, "decision_id": decision["id"], "symbol": symbol, "side": "BUY",
            "size_units": filled_units, "limit_price": price,
            "stop_price": decision["stop_price"], "target_price": decision["target_price"],
            "state": fill_result.get("state", "FILLED"), "broker_order_id": fill_result.get("broker_id"),
            "filled_units": filled_units, "avg_fill_price": actual_price, "commission_paid": commission,
            "pool": pool_name, "submitted_at": _utc_now_iso(),
            "filled_at": _utc_now_iso() if fill_result.get("state") == "FILLED" else None,
        }
        await db.insert("orders", order)

        if fill_result.get("state") == "FILLED":
            await db.insert("positions", {
                "symbol": symbol, "side": "LONG", "size_units": filled_units,
                "entry_price": actual_price, "current_price": actual_price,
                "stop_price": decision["stop_price"], "target_price": decision["target_price"],
                "unrealized_pnl_usd": 0.0, "unrealized_pnl_pct": 0.0,
                "score_at_entry": decision.get("score", 0), "current_score": decision.get("score", 0),
                "pool": pool_name,
            })

        await db.update("decisions", {"status": "executed", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
        log.info("decision_executed", mode=mode, pool=pool_name, symbol=symbol,
                 size=filled_units, price=actual_price, commission=commission)
        return order

    except Exception as e:
        log.error("execution_failed", mode=mode, pool=pool_name, symbol=symbol, error=str(e), exc_info=True)
        try:
            await db.update("decisions", {"status": "failed", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
        except Exception:
            pass
        return None


async def execute_add(decision: dict, position: dict | None, pool_name: str, db_config: dict | None = None) -> dict | None:
    """Compra un tramo de acumulación a MERCADO: abre la posición LONG (position=None) o la suma a la abierta,
    promediando el precio de entrada por unidades. Mercado y no límite al último precio: en un broker real/testnet
    una orden límite puede quedar abierta y llenarse después sin registro. Una orden no llenada se intenta cancelar.
    La comisión queda en orders.commission_paid. None si falló."""
    db = get_db()
    symbol = decision["symbol"]
    ac = asset_class_of(symbol)
    cfg = await _config(db_config)
    broker = await get_broker(cfg, asset_class=ac)
    mode = current_mode(ac)
    size = float(decision["size_units"])
    price = float(decision["entry_price"])
    try:
        if await _kill_active(db):
            log.warning("add_blocked_kill_switch", symbol=symbol, mode=mode)
            await db.update("decisions", {"status": "blocked", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
            return None
        order_id = str(uuid.uuid4())
        if is_paper(ac):
            fill_px = paper_fill_price(price, "BUY", paper_slippage(cfg))
            fill = {"broker_id": f"paper_{uuid.uuid4().hex[:12]}", "state": "FILLED", "filled_units": size,
                    "avg_fill_price": fill_px, "commission": size * fill_px * 0.001}
        else:
            fill = await broker.place_order(client_order_id=order_id, symbol=symbol, side="BUY", size=size,
                                            limit_price=None)
            if fill.get("state") != "FILLED":
                # una suma parcial o pendiente desalinearía el precio medio: se cancela, se marca fallida y se reintenta
                log.error("add_not_filled", mode=mode, symbol=symbol, state=fill.get("state"), error=fill.get("error"))
                if fill.get("broker_id"):
                    try:
                        await broker.cancel_order(fill["broker_id"])
                    except Exception as ce:
                        log.error("add_cancel_failed", symbol=symbol, broker_id=fill.get("broker_id"), error=str(ce))
                await db.update("decisions", {"status": "failed", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
                return None
        units = float(fill.get("filled_units") or size)
        px = float(fill.get("avg_fill_price") or price)
        commission = float(fill.get("commission") or 0)
        order = {
            "id": order_id, "decision_id": decision["id"], "symbol": symbol, "side": "BUY",
            "size_units": units, "limit_price": price, "stop_price": decision["stop_price"],
            "target_price": decision["target_price"], "state": "FILLED", "broker_order_id": fill.get("broker_id"),
            "filled_units": units, "avg_fill_price": px, "commission_paid": commission, "pool": pool_name,
            "submitted_at": _utc_now_iso(), "filled_at": _utc_now_iso(),
        }
        await db.insert("orders", order)
        if position is None:
            new_px = px
            await db.insert("positions", {
                "symbol": symbol, "side": "LONG", "size_units": units, "entry_price": px, "current_price": px,
                "stop_price": decision["stop_price"], "target_price": decision["target_price"],
                "unrealized_pnl_usd": 0.0, "unrealized_pnl_pct": 0.0,
                "score_at_entry": decision.get("score", 0), "current_score": decision.get("score", 0),
                "pool": pool_name, "strategy": decision.get("strategy_tag"),
            })
        else:
            old_units, old_px = float(position["size_units"]), float(position["entry_price"])
            new_units = old_units + units
            new_px = (old_units * old_px + units * px) / new_units
            await db.update("positions", {"size_units": new_units, "entry_price": new_px,
                                          "stop_price": decision["stop_price"], "target_price": decision["target_price"]},
                            {"symbol": symbol, "pool": pool_name})
        await db.update("decisions", {"status": "executed", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
        log.info("position_added", mode=mode, pool=pool_name, symbol=symbol, units=units, price=px, avg=new_px)
        return order
    except Exception as e:
        log.error("execute_add_failed", mode=mode, pool=pool_name, symbol=symbol, error=str(e), exc_info=True)
        try:
            await db.update("decisions", {"status": "failed", "executed_at": _utc_now_iso()}, {"id": decision["id"]})
        except Exception:
            pass
        return None


async def execute_sell(position: dict, exit_price: float, exit_reason: str,
                       pool_name: str, db_config: dict | None = None) -> dict | None:
    """Vende una posición (o la parte indicada en position["size_units"]). None si el broker no llenó."""
    symbol = position["symbol"]
    ac = asset_class_of(symbol)
    cfg = await _config(db_config)
    broker = await get_broker(cfg, asset_class=ac)
    mode = current_mode(ac)
    size = float(position["size_units"])

    # Una posición abierta por el simulador interno (orden paper_…) se cierra en el simulador,
    # aunque el broker de ese mercado haya cambiado después: el broker real no la tiene.
    born_paper = False
    if not is_paper(ac):
        try:
            last = await get_db().select("orders", ["broker_order_id"], {"symbol": symbol, "pool": pool_name, "side": "BUY"},
                                         order_by="-submitted_at", limit=1)
            born_paper = bool(last) and str(last[0].get("broker_order_id") or "").startswith("paper_")
        except Exception as e:
            log.warning("sell_origin_lookup_failed", symbol=symbol, error=str(e))

    try:
        if is_paper(ac) or born_paper:
            if born_paper:
                mode = "paper (posición nacida en simulador)"
            # Cerrar un SHORT es comprar: paga más.
            short = _is_short(position.get("entry_price"), position.get("stop_price"))
            fill_px = paper_fill_price(float(exit_price), "BUY" if short else "SELL", paper_slippage(cfg))
            fill_result = {
                "broker_id": f"paper_{uuid.uuid4().hex[:12]}", "state": "FILLED",
                "filled_units": size, "avg_fill_price": fill_px, "commission": size * fill_px * 0.001,
            }
        else:
            fill_result = await broker.place_order(client_order_id=str(uuid.uuid4()), symbol=symbol, side="SELL", size=size)
            if fill_result.get("state") != "FILLED":
                log.error("sell_not_filled", mode=mode, symbol=symbol, state=fill_result.get("state"),
                          error=fill_result.get("error"))
                return None
            fill_result["commission"] = float(fill_result.get("commission") or 0)
            fill_result["avg_fill_price"] = float(fill_result.get("avg_fill_price") or exit_price)

        log.info("sell_executed", mode=mode, pool=pool_name, symbol=symbol,
                 price=fill_result["avg_fill_price"], reason=exit_reason)
        return fill_result
    except Exception as e:
        log.error("sell_failed", mode=mode, symbol=symbol, error=str(e), exc_info=True)
        return None

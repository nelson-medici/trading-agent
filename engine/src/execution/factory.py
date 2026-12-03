"""
Factory de brokers: uno por clase de activo.

  cripto   → config `execution.broker`          → paper | binance_testnet | binance
  acciones → config `execution.equities_broker` → paper | alpaca_paper | alpaca

La clase de activo se deduce del símbolo: cripto se escribe "BTC/USDT"; acciones y ETFs sin barra.

Guards de seguridad:
  - binance (real) y alpaca (real) requieren ENV=live; si no, caen a paper.
  - binance_testnet requiere ENV=paper o live.
  - alpaca_paper es dinero simulado en Alpaca: se permite en cualquier ENV.
  - Cada broker real loguea WARNING al instanciarse.
"""
import structlog
from src.core.config import get_env
from src.execution.broker_base import BrokerBase
from src.execution.broker_paper import PaperBroker
from src.execution.broker_binance import BinanceBroker

log = structlog.get_logger()

CRYPTO, EQUITIES = "crypto", "equities"
PAPER_MODES = {"paper"}
LIVE_MODES = {"binance", "alpaca"}

_instances: dict[str, BrokerBase] = {}
_modes: dict[str, str] = {}


def asset_class_of(symbol: str) -> str:
    return CRYPTO if "/" in symbol else EQUITIES


def get_broker_mode(db_config: dict | None = None, asset_class: str = CRYPTO) -> str:
    env = get_env()
    key = "execution.broker" if asset_class == CRYPTO else "execution.equities_broker"
    mode = "paper"
    if db_config:
        broker_cfg = db_config.get(key, {})
        if isinstance(broker_cfg, dict):
            mode = broker_cfg.get("broker", "paper") or "paper"

    valid = {"paper", "binance_testnet", "binance"} if asset_class == CRYPTO else {"paper", "alpaca_paper", "alpaca"}
    if mode not in valid:
        log.warning("broker_mode_invalid", requested=mode, asset_class=asset_class, reason="falling back to paper")
        return "paper"
    if mode in LIVE_MODES and env.env != "live":
        log.warning("broker_mode_blocked", requested=mode, env=env.env,
                    reason="ENV must be 'live' to use a real broker. Falling back to paper.")
        return "paper"
    if mode == "binance_testnet" and env.env == "dev":
        log.warning("broker_mode_blocked", requested=mode, env=env.env,
                    reason="ENV must be 'paper' or 'live' for testnet. Falling back to paper.")
        return "paper"
    return mode


def create_broker(mode: str) -> BrokerBase:
    if mode == "binance":
        log.warning("🔴 LIVE BROKER INSTANTIATED — real money operations enabled", mode=mode)
        return BinanceBroker(testnet=False)
    if mode == "binance_testnet":
        log.info("broker_created", mode=mode, note="testnet — no real money")
        return BinanceBroker(testnet=True)
    if mode in ("alpaca", "alpaca_paper"):
        from src.execution.broker_alpaca import AlpacaBroker
        if mode == "alpaca":
            log.warning("🔴 LIVE BROKER INSTANTIATED — real money operations enabled", mode=mode)
        else:
            log.info("broker_created", mode=mode, note="Alpaca paper — no real money")
        try:
            return AlpacaBroker(paper=(mode == "alpaca_paper"))
        except RuntimeError as e:
            # sin claves en .env: seguir en paper interno antes que dejar el pool sin ejecutar
            log.error("alpaca_unavailable_falling_back_to_paper", error=str(e))
            return PaperBroker()
    log.info("broker_created", mode=mode)
    return PaperBroker()


async def get_broker(db_config: dict | None = None, force_new: bool = False,
                     asset_class: str = CRYPTO) -> BrokerBase:
    """Singleton por clase de activo. Se recrea si el modo cambió en la config."""
    mode = get_broker_mode(db_config, asset_class)
    inst = _instances.get(asset_class)
    if inst is not None and _modes.get(asset_class) == mode and not force_new:
        return inst
    if inst is not None and _modes.get(asset_class) != mode:
        log.info("broker_mode_changed", asset_class=asset_class, old=_modes.get(asset_class), new=mode)
        try:
            await inst.close()
        except Exception:
            pass
    inst = create_broker(mode)
    _instances[asset_class] = inst
    _modes[asset_class] = "paper" if isinstance(inst, PaperBroker) else mode
    return inst


def current_mode(asset_class: str = CRYPTO) -> str:
    return _modes.get(asset_class, "paper")


def is_live(asset_class: str = CRYPTO) -> bool:
    """True si ese mercado opera con dinero real."""
    return _modes.get(asset_class) in LIVE_MODES


def is_paper(asset_class: str = CRYPTO) -> bool:
    """True si las órdenes de ese mercado se simulan internamente (no van a ningún broker)."""
    return _modes.get(asset_class, "paper") in PAPER_MODES

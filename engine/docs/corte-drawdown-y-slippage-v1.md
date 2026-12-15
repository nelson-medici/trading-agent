# Corte por drawdown consolidado y slippage del simulador (v1, 2026-12-15)

## Problema (diagnóstico 2026-12-15)
- `risk.drawdown.total_kill_pct = 0,12` estaba configurado pero no corría: `RiskGate` (src/risk/gate.py) no se instancia
  en ningún lado y `DrawdownTracker` leía el último snapshot de cualquier pool (Savings ≈ 2,5 USD).
- El executor solo miraba el kill switch con broker real: en paper y testnet (todo lo que corre hoy) el kill switch manual
  no bloqueaba entradas.
- El simulador interno llenaba al precio exacto; `execution.broker.slippage_pct` (0,0005) no se usaba.

## Cambio
- `src/risk/drawdown_guard.py`, llamado al final de `snapshot_equity` (cada 15 min) solo si todos los pools se
  snapshotearon. Equity consolidada = suma de pools (Savings incluido). HWM = máx(HWM guardado ajustado por flujo externo,
  capital externo neto, equity). DD ≥ total_kill_pct → `kill_switch.activate`. Estado en config `risk.drawdown_consolidated`
  (se escribe solo cuando cambia el HWM o el capital externo).
- Executor: `execute_decision` y `execute_add` respetan el kill switch en todos los modos. Las salidas no se bloquean.
- Simulador interno (`is_paper` o posición nacida paper): compra a precio × (1 + slippage), venta a precio × (1 − slippage),
  comisión 0,1 % sobre el precio llenado. Testnet/Alpaca no cambian (el broker fija el precio).

## Política sin cambios
Umbral 12 % desde el HWM, sin reanudación automática (cli/portal). daily_pause_pct y weekly_conservative_pct siguen sin
implementar. Al activarse bloquea también los tramos de core_accum.

## Re-baseline
Los trades llenados por el simulador interno desde este commit incluyen ≈0,05 % por lado de slippage: no comparar su
PnL con los anteriores sin ajustar. Hoy cripto usa Binance testnet y acciones Alpaca paper, así que el efecto es chico.

## Rollback
Revertir el commit. Para desactivar solo el corte sin código: subir `risk.drawdown.total_kill_pct` (decisión de Nelson).

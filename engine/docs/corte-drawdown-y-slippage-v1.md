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

- SHORT: la entrada simulada vende (precio × (1 − s)) y el cierre compra (precio × (1 + s)). La equity del snapshot
  valúa los SHORT como tales (`position_value`); antes un short ganador figuraba como pérdida y podía disparar el corte.
- El guard no corre si un pool con saldo de capital falta en el snapshot (evita disparos falsos por datos parciales).

## v1.1 · Lado explícito (2026-12-15)
- `positions.side` es la fuente de verdad (`src/execution/position_side.py`). El executor escribe SHORT en entradas cortas.
  watch_positions, _close_paper_position, position_value y execute_sell usan el lado; la regla `stop > entry` queda solo
  para filas sin lado. Antes un LONG con trailing por encima de la entrada se cerraba y registraba como SHORT (PnL invertido).

## Pendiente conocido
- El take-profit parcial de SHORT en `watch_positions` calcula el cierre sin pasar por el executor (sin slippage).
- Con broker externo, una decisión SELL se envía como orden BUY (orders.side siempre BUY) aunque la posición ahora se
  registra SHORT (legado; hoy las entradas por score están en sombra).
- El trailing stop no corre: tras el TP parcial el stop queda en la entrada y `risk = |entry − stop|` da 0. Guardar el 1R
  inicial en la posición.

## Política sin cambios
Umbral 12 % desde el HWM, sin reanudación automática (cli/portal). Ojo: si se desactiva a mano con el DD todavía
≥ 12 %, el guard lo vuelve a activar en el siguiente snapshot (15 min). Reanudar de verdad exige decidir un nuevo HWM
(editar `risk.drawdown_consolidated`) o subir el umbral: es una decisión de política de Nelson. daily_pause_pct y weekly_conservative_pct siguen sin
implementar. Al activarse bloquea también los tramos de core_accum.

## Re-baseline
Los trades llenados por el simulador interno desde este commit incluyen ≈0,05 % por lado de slippage: no comparar su
PnL con los anteriores sin ajustar. Hoy cripto usa Binance testnet y acciones Alpaca paper, así que el efecto es chico.

## Rollback
Revertir el commit. Para desactivar solo el corte sin código: subir `risk.drawdown.total_kill_pct` (decisión de Nelson).

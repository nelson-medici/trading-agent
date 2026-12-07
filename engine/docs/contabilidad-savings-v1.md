# Contabilidad de Savings — v1 (2026-12-07)

## Regla
Savings recibe el 40 % de la ganancia NETA realizada (`trades.pnl_usd`, ya neto de comisión) de cada operación rentable de cualquier pool distinto de `savings` (scalper, core, tactical, equities y futuros). El 60 % queda en el pool de origen. Pérdidas, resultado neutro y ganancias no realizadas no transfieren. Cada transferencia es un par atómico de `capital_events` (retiro del pool origen + depósito en savings) con la clave `[savings_split v1 trade=<uuid>]` en `notes`: no cambia el patrimonio consolidado ni cuenta como rentabilidad.

## Implementación
- `src/portfolio/savings.py`: funciones puras + `reconcile_savings` (idempotente).
- Job `savings_reconcile` cada 1 min: único lugar que crea transferencias.
- Eliminado: split de fin de sesión del scalper (40 %→30 % sobre PnL de sesión, nunca grabó por faltar `balance_after_usd`) y `_redistribute_savings` del auto_tuner (sacaba 70 % de Savings cada 6 h; nunca se ejecutó porque Savings siempre fue 0). Retiros de Savings: solo decisión explícita, nunca automáticos.

## Histórico (sin reescribir registros)
- Al desplegar, el primer ciclo crea transferencias de catch-up para los trades ganadores históricos, fechadas al momento del despliegue y marcadas `backfill`. Estimado al 2026-12-07: tactical 7 trades (≈ USD 1,84) y scalper 6 trades (≈ USD 0,54).
- No hubo transferencias ni redistribuciones previas que corregir.

## Métricas: re-baseline
- HWM, drawdown y daily_pnl por pool ahora descuentan los flujos de capital (aportes, retiros, transferencias): un flujo no es ganancia ni pérdida.
- Re-baseline único por pool (config `accounting.hwm_flow_adjusted_v1`): HWM recalculado como max(equity_s + flujos posteriores a s). Core pasa de HWM 200 / DD 51 % (falso, por el retiro de 100 del 2026-11-29) a HWM ≈ 100 / DD ≈ 2,4 %.
- Snapshots anteriores al despliegue quedan como están (instrumento v0); comparar drawdowns solo dentro de la misma versión.
- El KPI de acierto (v_hit_rate_kpi) no cambia.

# Contabilidad de Savings — v1 (2026-12-07)

## Regla
Savings recibe el 40 % de la ganancia NETA realizada (`trades.pnl_usd`, neto de comisión de entrada y salida desde el corte; ver más abajo) de cada operación rentable de cualquier pool distinto de `savings` (scalper, core, tactical, equities y futuros). El 60 % queda en el pool de origen. Pérdidas, resultado neutro y ganancias no realizadas no transfieren. Cada transferencia es un par atómico de `capital_events` (retiro del pool origen + depósito en savings) con la clave `[savings_split v1 trade=<uuid>]` en `notes`: no cambia el patrimonio consolidado ni cuenta como rentabilidad.

## Implementación
- `src/portfolio/savings.py`: funciones puras + `reconcile_savings` (idempotente).
- Job `savings_reconcile` cada 1 min: único lugar que crea transferencias.
- Eliminado: split de fin de sesión del scalper (40 %→30 % sobre PnL de sesión, nunca grabó por faltar `balance_after_usd`) y `_redistribute_savings` del auto_tuner (sacaba 70 % de Savings cada 6 h; nunca se ejecutó porque Savings siempre fue 0). Retiros de Savings: solo decisión explícita, nunca automáticos.

## Histórico (sin reescribir registros)
- Al desplegar, el primer ciclo crea transferencias de catch-up para los trades ganadores históricos, fechadas al momento del despliegue y marcadas `backfill`. Estimado al 2026-12-07: tactical 7 trades (≈ USD 1,78 sobre base neta de ambas comisiones) y scalper 6 trades (≈ USD 0,54).
- No hubo transferencias ni redistribuciones previas que corregir.

## Métricas: re-baseline
- HWM, drawdown y daily_pnl por pool ahora descuentan los flujos de capital (aportes, retiros, transferencias): un flujo no es ganancia ni pérdida.
- Re-baseline único por pool (config `accounting.hwm_flow_adjusted_v1`): HWM recalculado como max(equity_s + flujos posteriores a s). Core pasa de HWM 200 / DD 51 % (falso, por el retiro de 100 del 2026-11-29) a HWM ≈ 100 / DD ≈ 2,4 %.
- Snapshots anteriores al despliegue quedan como están (instrumento v0); comparar drawdowns solo dentro de la misma versión.
- El KPI de acierto (v_hit_rate_kpi) no cambia.

## Comisión de dos puntas en el ledger (corte `accounting.ledger_two_sided_fees_since`)
- Cambio de instrumento: desde el corte, `trades.pnl_usd` es neto de AMBAS comisiones y `commission_usd` suma entrada + salida en los tres caminos de `jobs.py` que insertan en `trades` (partial TP SHORT, partial TP LONG y `_close_paper_position`). La comisión de entrada se estima con la misma tasa por punta que la de salida: `entry_commission_from_exit = comm_salida * entry_price / exit_price` (exacto en paper, 0,1 %). Antes solo se descontaba la de salida (la de entrada vivía en `orders.commission_paid` y nunca llegaba al ledger ni al cash).
- Consecuencia: Σpnl y equity dejan de sobrestimar la comisión de entrada desde el corte. Las filas viejas no se reescriben. El scalper ya grababa ambas puntas y no cambia.
- El corte se fija una sola vez (`ensure_ledger_cutover`: al arrancar, antes de registrar jobs, y como respaldo al inicio de `reconcile_savings`). Nunca se pisa un valor existente.
- Base del split (`split_base`): fila con `exit_at` anterior al corte cuyo `strategy_name` no empieza con `scalper` (comisión de una sola punta) -> `pnl_usd - commission_usd * entry_price / exit_price`. Cualquier otra fila -> `pnl_usd`. Si la base es <= 0 no transfiere (p. ej. bruto 0,08 sobre USD 50 con 0,1 % por punta: pnl_usd 0,03, base -0,02). Las notas de la transferencia muestran la base neta usada.
- Las filas de `capital_events` que crea el reconcile llevan `performed_at` con el reloj del engine (mismo formato que `_utc_now_iso`), igual que `equity_snapshots.ts`.

## Vistas SQL (sin migración)
`v_dashboard_summary.core_invested` / `tactical_invested` ahora bajan con las transferencias (aportes netos incluyen los retiros internos hacia Savings); `total_invested` no cambia porque el depósito en Savings lo compensa. El portal calcula el P&L de cada vertical sumando de vuelta lo transferido (ver `OverviewView.tsx`).

## Otras métricas que cambian desde el corte (comparar solo dentro de la misma versión)
- Win rate, EV, profit factor y Σpnl de core/tactical/equities (portal evidence/history, vistas `v_effectiveness_*`, `learning/analyzer.py` → auto_tuner): una operación con ganancia bruta menor que ambas comisiones pasa de win a loss. Ventanas que crucen el corte mezclan v0 y v1.
- P&L por vertical en el portal: base = capital externo neto del pool (aportes − retiros manuales) en lugar de la constante inicial; lo transferido a Savings se suma de vuelta. El retiro manual de 100 de core ya no aparece como pérdida.
- El cash de core/tactical/equities sigue incluyendo las comisiones de entrada no descontadas de filas anteriores al corte (sin entrada correctiva; sobrestimación acumulada < USD 0,2).

## Riesgos conocidos aceptados (validación 2026-12-07)
- Si el corte no se puede crear al arrancar y tampoco en los primeros ciclos, cierres hechos en ese lapso se tratarían como legados y transferirían de menos. Probabilidad baja.
- Si falla la lectura paginada de `capital_events` en el portal, el P&L por vertical vuelve al cálculo viejo sin aviso.
- Depósitos/retiros manuales usan el reloj de la base; con desfase de segundos pueden escapar del ajuste de flujo de un snapshot.
- La etiqueta `backfill` se aplica a cualquier transferencia que llegue con más de 10 min de atraso.

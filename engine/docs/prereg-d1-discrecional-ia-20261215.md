# D1 — Track Discretionary AI (libro sandbox `ai_discretionary`)

Preregistro escrito el 2026-12-15 ~00:50 UTC, **antes** de registrar las primeras decisiones y antes de conocer su resultado.

## Por qué

Las instrucciones del proyecto piden comparar tres enfoques (Quant, Discretionary AI, Hybrid AI) en condiciones
comparables. El track discrecional nunca se montó: todo lo medido hasta hoy es Quant (reglas determinísticas), y casi
todo quedó refutado (E19–E32). Nelson (2026-12-15) pide cambiar el enfoque si hace falta. D1 mide si el juicio
financiero de Claude, con lectura top-down multitemporal, tiene borde neto de costos que las reglas no capturan.

## Hipótesis

H-D1: las operaciones discrecionales de Claude, registradas antes del resultado y resueltas por código con costos de
perps, tienen expectancia neta positiva y profit factor > 1.

## Qué es una decisión

Una fila en `predictions` con `source = 'discretionary_claude'`, `pool = 'sandbox'` y `context.book = 'ai_discretionary'`,
insertada ANTES de que empiece la ventana. Campos:

- `symbol` (formato `BTC/USDT`), `bias` (`bullish` = largo, `bearish` = corto, `neutral` = NO TRADE / WAIT / AVOID),
  `price_at_prediction` (precio de referencia al decidir), `expected_target`, `expected_stop`, `eval_window_hours`.
- `context`: `version` ("D1"), `decision` (BUY/SELL/NO TRADE/…), `entry` (`market` | `limit`), `limit_price`,
  `fill_by` (ISO; después de esa hora la orden límite se cancela), `expires_at` (ISO; salida a mercado por tiempo),
  `notional_usd`, `risk_pct` (pérdida en el stop / capital del libro), `conviction` (low/moderate/high),
  `p_subjective` (probabilidad subjetiva de tocar el objetivo antes que el stop; NO calibrada), `thesis`,
  `invalidation`, `timeframes` (lectura mensual/semanal/diaria/gatillo).
- Gestión posterior: una fila nueva con `context.action = 'close'` y `context.target_id = <id de la decisión>` cierra a
  mercado en la primera vela 5m que abre después de registrarla. No se edita ni se borra una decisión (trigger en la base).

## Resolución (código, no Claude)

`engine/src/sandbox/discretionary.py`, cada 5 min con velas 5m CERRADAS de Binance spot, solo velas cuya apertura es
igual o posterior a `predicted_at`:

- `market`: entra a la apertura de la primera vela 5m posterior a la decisión. Si esa apertura ya está más allá del
  stop o del objetivo (referencia vieja), no entra: `cancelled` con `exit_reason = 'incoherente_al_entrar'`.
- Cada operación se vincula a su decisión por `sandbox_trades.decision_id`.
- `limit`: se llena solo si el precio ATRAVIESA el límite (largo: mínimo < límite; corto: máximo > límite), al precio
  límite. En la vela del llenado solo cuenta el stop. Sin llenado antes de `fill_by` → `cancelled` (no cuenta como trade).
- Abierta: si una vela ABRE más allá del stop o del objetivo (hueco), sale a esa apertura; si no, stop primero (si
  stop y objetivo caen en la misma vela, gana el stop); objetivo solo si se atraviesa; al llegar a `expires_at`, sale al
  cierre de la vela. `exit_ts` es la apertura de la vela de salida (misma convención que book.py).
- Activo que nunca devolvió velas (no existe en Binance spot): la límite se cancela 24 h después de `fill_by`
  (`sin_datos`). Una falla de red no cancela nada: se espera a que vuelvan los datos.
- Hueco a favor sobre el objetivo: se llena AL objetivo (orden límite en reposo), no a la apertura.
- Registro: insertar con `predicted_at` por defecto (`now()` de la base), nunca con la hora del cliente.
- Costos perps VIP0: entrada maker 0,02 % (límite) o taker 0,05 % + slippage 0,02 % (mercado); salida maker 0,02 % en
  objetivo, taker + slippage en stop/tiempo/cierre manual; funding 0,01 % por cada 8 h abiertas, cobrado siempre
  (conservador, sin importar el lado).
- Capital: USD 100 virtuales, separado del portafolio de USD 400 y de los otros libros del sandbox. 40 % de cada
  ganancia neta va al balde savings del libro. Apalancamiento bruto máximo 3× el capital de trading: una decisión que lo
  supera se registra como `cancelled` con `exit_reason = 'rechazada_apalancamiento'`.

## Métricas y criterio (fijados hoy)

- Primaria: EV neto por operación (% sobre nocional) y PF neto en USD, solo operaciones llenadas y cerradas.
- Muestra mínima: n ≥ 30 operaciones cerradas o 2027-02-15, lo que llegue último para decidir (lectura intermedia a los
  30 días, solo informativa).
- Aceptación: EV neto > 0 con IC 90 % bootstrap (10.000 remuestreos) por encima de 0, PF > 1,2, y mejor que las dos
  bases sobre las mismas decisiones.
- Bases (mismas decisiones, mismo período):
  - B1 "mercado ingenuo": entrar a mercado al decidir, mismo lado, sin stop ni objetivo, salir en `expires_at`.
    Mide si la elección de niveles agrega algo sobre la sola dirección.
  - B2 "sin juicio": comprar y mantener el mismo activo (largo) en la misma ventana. Mide si el juicio de dirección
    agrega algo en este régimen.
  - B3 quant: libros `swing1h_tendencia`, `wick5m_d3`, `wick5m_cascada` y `scalp5m_control_acierto` en las mismas
    fechas (EV y PF por libro).
- Calibración: Brier de `p_subjective` contra el resultado (objetivo antes que stop) con n ≥ 30.
- Rechazo: EV neto ≤ 0 o PF < 1 con n ≥ 30 → el track discrecional puro se cierra como refutado en este régimen y se
  documenta; Hybrid (D2) solo se abre si alguna subclase (p. ej. largos en zona de capitulación) muestra señal.
- Todas las decisiones cuentan, incluidas las NO TRADE (se evalúan contrafactualmente contra B1, sin sumar al P&L).

## Qué no se permite

- Registrar una decisión con `predicted_at` anterior a la hora de la transacción o cambiarla después (los triggers de
  la migración 031 lo bloquean; la decisión
  también queda en `engine/docs/decisiones-d1/AAAA-MM-DD.md` con su commit).
- Mover stops a favor del resultado observado sin una fila de cierre/nueva decisión registrada antes.
- Sumar este libro al portafolio operativo: promoción solo por la compuerta, con n ≥ 30 y la aceptación de arriba.

## Cambios v1.1 (2026-12-15, antes de que se resolviera cualquier decisión)

Tras el rechazo del validador independiente: vínculo por `decision_id`; hueco contra el stop sale a la apertura y hueco
a favor sobre el objetivo se llena al objetivo; registro siempre con el `predicted_at` por defecto de la base; entrada a
mercado incoherente con el precio real se cancela; `predicted_at` no puede ser anterior a la transacción (antes se
toleraban 5 min); límites de un activo sin datos se cancelan 24 h después de `fill_by`. Solo mecánica de resolución: hipótesis, métricas, bases
y criterio de aceptación no cambiaron.

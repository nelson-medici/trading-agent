# E13 — Entrada escalonada en capitulación de BTC/ETH para Core (preregistro)

Escrito: 2026-12-07, commit cbe8ad5 (11:12 UTC), **antes de correr nada**. Origen: pregunta de Nelson (07/12): BTC tocó ~41,3k el
05/12 y rebotó a ~47,7k; ¿por qué no compró aunque fuera una parte?

## Sesgo declarado
La hipótesis nace de observar un rebote que ya ocurrió (sesgo de retrospectiva). Por eso: (1) la regla se evalúa sobre
**todos** los eventos que la habrían disparado en tiempo real, incluidos los que siguieron cayendo; (2) el período del
estudio previo de rebote (`backtest_bounce.py --days 730`, ≈ dic-2024 → dic-2026) ya se observó y **no se usa**; (3) ese
estudio tocó el período posterior a 2025-06-30, así que esta familia no tiene holdout limpio: la validación decisoria es
**prospectiva en sombra**.

## Hechos del caso (07/12, tabla ohlcv 1h; ilustración n=1, no evidencia)
- z24 (retorno 24 h / (σ horaria 30 d·√24)) de BTC: −3,81 el 03/12 09:00 (53,0k) → la estrategia bounce compró a
  52.745 el 03/12 11:31; segunda ola z ≤ −3 desde el 04/12 21:00 (48,1k) con mínimo z = −6,13 el 05/12 12:00 (41,3k).
- El rebote del 05/12 no podía operarse por dos motivos: la regla bounce permite **un disparo por activo cada 72 h**
  (bloqueado hasta 06/12 09:00) y el motor estuvo **sin precios** del 04/12 14:58 al 06/12 16:44 (incidente IP).
- La compra del 03/12 salió por tiempo a 46.754 (−11,4 %, −2,82 USD). La "compra barata" se adelantó una ola.

## Hipótesis
H1: una entrada **escalonada por profundidad** (tramos al cruzar z24 ≤ −3, ≤ −4,5 y ≤ −6, cada uno 1/3 de la
asignación) tiene mayor retorno neto por evento que la entrada única actual (primer cruce de z24 ≤ −3), sin peor
evento peor.
H2: el escalonado tiene retorno neto por evento > 0.

## Regla (fija)
- Activos: BTC/USDT y ETH/USDT, velas 1h de Binance spot, solo velas cerradas.
- Evento: primer cruce de z24 ≤ −3 tras ≥ 72 h sin estar en un evento del mismo activo. El evento dura hasta 72 h
  después del **último** tramo ejecutado.
- Tramos: T1 al cruzar −3, T2 al cruzar −4,5, T3 al cruzar −6, dentro del evento. Entrada a la apertura de la vela
  siguiente al cruce. Nocional por tramo = 1/3 de la asignación del evento.
- Salida: todos los tramos juntos al cierre de la vela 72 h después del último tramo. Stop de desastre: −18 % sobre el
  precio medio (como bounce). Sin objetivo.
- Costo: 0,20 % ida y vuelta por tramo (taker). Sensibilidad: 0,40 %.
- Exposición máxima hipotética en Core: 30 % del pool (USD 30) por evento y activo; el resultado se informa en % por
  evento, sin apalancamiento.
- Compuerta de tendencia: E13 la **ignora a propósito** (como bounce), porque la tesis es contratendencia de corto
  plazo. El conflicto con E11 (en diario la reversión pierde) se mide, no se asume: ver base (d).

## Bases
(a) Entrada única actual: todo el nocional en T1, salida 72 h después (regla bounce).
(b) No operar (0).
(c) Comprar a la apertura siguiente al primer cruce y mantener 7 días.
(d) Mismo escalonado pero solo en eventos con EMA20 diaria > EMA50 (régimen alcista) vs bajista: dependencia de régimen.

## Datos y período
- Desarrollo: 2017-08-17 → 2024-11-30 (antes del período ya visto). Velas 1h de Binance (API pública), descargadas en la
  notebook del motor (la nube no llega a Binance).
- Holdout: no hay limpio (ver sesgo). Validación decisoria: sombra prospectiva desde la integración.

## Métricas
Por variante: eventos (n) y fechas independientes (eventos de BTC y ETH a ≤ 24 h cuentan como una fecha), retorno neto
medio por evento, mediana, % positivos con Wilson 95 %, peor evento, MAE media (caída máxima antes de salir), tramos
medios ejecutados, desglose por régimen y por mitad temporal.

## Criterio
- p-valor unilateral de Δ = media(escalonado) − media(entrada única) > 0 por bootstrap por fecha de evento (10.000
  réplicas, semilla 13). Dos pruebas (H1, H2): Bonferroni α = 0,025.
- **Pasa a sombra** si: ≥ 20 fechas independientes, H1 p < 0,025, peor evento no peor que el de (a), y Δ > 0 en ambas
  mitades. Si no: rechazado o no concluyente, se registra igual en `trial_registry.jsonl`.
- **Sombra prospectiva** (si pasa): registra cada tramo en tiempo real con capital virtual USD 100 independiente, sin
  operar el pool Core. Decisión operativa al llegar a 8 eventos prospectivos: media neta > 0 y > entrada única → se
  propone para Core por la compuerta; si no, se descarta.
- Un ajuste de umbrales después de ver resultados invalida la corrida: nueva variante con preregistro propio.

## Enmienda v1.1 (2026-12-07, commit 0e5632a (11:16 UTC), antes de cualquier corrida; solo hay tests sintéticos)
Al implementar apareció que medir el escalonado en % de la asignación completa compara exposiciones distintas: un
evento con solo T1 invierte 1/3 y la base (a) invierte todo, así que H1 quedaría sesgada por tamaño y no mide lo que
pregunta (si escalonar consigue mejor precio medio y mejor resultado). Cambio:
- **Métrica primaria de H1, H2, peor evento y mitades:** retorno neto sobre **capital desplegado** por evento (media de los
  tramos ejecutados, cada uno con igual nocional).
- Secundaria (informativa, no decide): retorno sobre la asignación completa (tramos no ejecutados = 0).
- Lo demás queda igual. Interpretaciones de implementación (cruce = primer cierre con z ≤ umbral; cooldown de 72 h
  contado desde el fin del evento; fecha independiente BTC/ETH ≤ 24 h encadenada; mitades por fechas independientes;
  < 20 fechas = no concluyente, si no rechazado) quedan fijadas tal como están en el código y sus tests.
- Horas y velas se cuentan por filas de velas 1h (como bounce); un hueco de datos de Binance alarga la ventana; se informa la cantidad de huecos > 1 h en el JSON.

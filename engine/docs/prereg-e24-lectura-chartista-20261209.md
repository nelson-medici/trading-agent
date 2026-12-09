# Preregistro E24: ¿qué indicadores de la lectura chartista anticipan el movimiento?

Fecha de registro: 2026-12-09 (antes de medir). Autor: Claude (hilo de rediseño de Analizar y Patrones).

## Por qué
Nelson pidió que Analizar proyecte el comportamiento del gráfico como lo hace un analista técnico: giros,
zonas, niveles, patrones, temporalidades mayores, y que se elija "el indicador más indicado" por evidencia.
El portal ya dibuja esa lectura (`portal/lib/analyzer.ts`, campo `outlook`, y `portal/lib/chartAnalysis.ts`).
Hoy cada motivo pesa 1 y la suma no está validada (`outlook.validated = false`). E24 mide qué motivos
tienen información y si la lectura completa anticipa algo.

## Código medido (fijado por contenido)
`analyzeMarket(velas, símbolo, temporalidad, mayores)` sin cambios. sha256 de los archivos:

    8cb7f6ab0a1ac8473f6fbe7923814a99eb17d3a8297fd5bf82d8b42225875a49  portal/lib/analyzer.ts
    8f4f9ec59b487e71ed5affe0c0daf44a23361dbb6abd8cb0b76609469559c572  portal/lib/chartAnalysis.ts
    6516d8e0bf6612b16882a817e18c026329d93aa6937d5b131caf96d250d1bf1d  portal/lib/chartPatterns.ts
    cf49cb776e0740964364982f4fabdd2059ce055ac2615a2d80323d5b4aacfb5a  portal/lib/projection.ts
    15df7b5c037b640e9d453ee679601295ad28c280606c8489992ac65de5842e57  portal/lib/patterns.ts
    ec0f0fe447817f8ebad2bb422a5926cdc2701e389bb58fa5dc28a49e49823299  portal/lib/candlePatterns.ts
    68cf1b718045e2b6745fde07f9e862e9ec60c21276edd2e529a63d52d86c1c07  portal/lib/utils.ts
    50d62ee94944170a96e803a894c43ed4e4324d6c28e865d9995486b9f13b4017  portal/lib/evidence.ts
    46efd253fae6f6c2bbc80e982e6d03e3ce271be0244b470524210f0cc493ccd9  portal/lib/evidence-e23.json

Si alguno cambia antes de correr E24, se copia esta versión a `research/e24/frozen/` y se mide la copia.

## Datos y muestreo (fijos)
- Universo: BTC ETH SOL XRP BNB DOGE ADA LINK AVAX LTC contra USDT, spot Binance, velas de 1h y 4h.
- Ventana: las últimas 500 velas cerradas de la temporalidad (es el valor por defecto del portal en 1h y 4h).
  Otros largos de ventana quedan fuera de esta medición.
- Temporalidades mayores, igual que el portal: velas nativas de Binance en 1d, 1w y 1M; para cada evaluación,
  las últimas 260 velas (o las que haya) cuyo cierre es anterior o igual al cierre de la vela evaluada.
- Una evaluación cada 20 velas (los horizontes no se solapan).
- Retorno de referencia para todo: de la apertura de la vela siguiente a la evaluada al cierre 20 velas después.
- Todas las monedas y las dos temporalidades se juntan en una sola prueba por unidad. El desglose por moneda
  o temporalidad es solo descriptivo y no cambia ninguna decisión.

## Hipótesis y unidades (13 pruebas)
- H1, once motivos, una prueba cada uno: (1) tendencia de la temporalidad, (2) tendencia diaria, (3) tendencia
  semanal, (4) tendencia mensual, (5) pendiente de las últimas 60 velas, (6) estructura de giros, (7) ruptura
  del último giro, (8) divergencia de RSI, (9) reparto de volumen, (10) posición contra el precio más
  negociado, (11) empuje de patrones. El motivo se identifica por el prefijo de su texto en `outlook.reasons`.
  Predicción: el signo del motivo (los neutros no cuentan). Estadístico: IC de Spearman entre el signo y el
  retorno de referencia. Se informa además el EV neto de operar el signo (costo 0,25 %), sin usarlo para decidir.
- H2, una prueba: lado de `outlook.lean` (neutral no opera). Estadístico: EV neto por operación con costo
  0,25 % ida y vuelta sobre el retorno de referencia.
- H3, una prueba (escenarios alcista y bajista juntos): en cada evaluación, para cada escenario cuyo texto no
  dice "se mantiene", se espera hasta 20 velas a que una vela cierre más allá de `triggerPrice`. Si ocurre,
  entrada a la apertura siguiente; salida al tocar `target`, o al tocar el nivel de ruptura menos (más, en
  el bajista) 1 ATR de 14 velas medido en la vela evaluada, o a las 20 velas de la entrada; si una vela toca
  los dos, cuenta la salida en contra. Estadístico: EV neto por operación con costo 0,25 %.

## Períodos
- Desarrollo: 2021-03-01 a 2024-06-30.
- Holdout: 2024-07-01 a 2026-12-08. Es el mismo período que E23 dejó sellado y sin abrir. Se abre una sola
  vez, solo para las unidades que pasen desarrollo. Si se ajusta algo después, queda invalidado para esta familia.

## Criterio estadístico
- p unilateral (estadístico ≤ 0) por bootstrap en bloques de un día, 2000 repeticiones.
- Benjamini-Hochberg q = 0,05 sobre las 13 pruebas. Muestra mínima n ≥ 100 por unidad; con menos, la unidad
  se informa como "insuficiente" y no pasa.
- Línea de base: E23 (score contextual IC −0,017; dirección de la proyección sin ventaja) y azar.

## Aceptación y qué se hace con el resultado
- Un motivo "informa" si pasa BH en desarrollo con IC > 0 y en holdout tiene n ≥ 100, IC > 0 y p < 0,05.
- H2 y H3 se aceptan si en desarrollo pasan BH con EV neto > 0 y PF > 1, y en holdout tienen n ≥ 100,
  EV neto > 0, PF > 1 y p < 0,05.
- Consecuencia operativa, fijada de antemano: los motivos que no informan salen de la suma y se muestran
  como contexto; los que informan se ponderan por su IC medido en desarrollo; la interfaz pasa a mostrar la
  frecuencia medida de la lectura. Si nada pasa, la lectura queda como dibujo descriptivo, rotulada
  "sin validar", y no se usa para abrir posiciones.

## Estado
Sin ejecutar. La nube no llega a Binance: se corre en el navegador de Nelson o en la notebook, como E23.

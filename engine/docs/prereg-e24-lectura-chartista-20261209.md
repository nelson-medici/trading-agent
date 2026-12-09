# Preregistro E24: ¿qué indicadores de la lectura chartista anticipan el movimiento?

Fecha de registro: 2026-12-09 (antes de medir). Autor: Claude (hilo de rediseño de Analizar y Patrones).

Versión 2, mismo día, también antes de medir (E24 no se ejecutó ni se bajó ningún dato): el portal sumó la
lectura de líneas de tendencia (toques, ruptura, retesteo, ruptura falsa). Se agregan el motivo 12 y las
hipótesis H4 y H5, pasan a ser 16 pruebas y se actualizan los sha256. Nada más cambia.

## Por qué
Nelson pidió que Analizar proyecte el comportamiento del gráfico como lo hace un analista técnico: giros,
zonas, niveles, patrones, temporalidades mayores, y que se elija "el indicador más indicado" por evidencia.
El portal ya dibuja esa lectura (`portal/lib/analyzer.ts`, campo `outlook`, y `portal/lib/chartAnalysis.ts`).
Hoy cada motivo pesa 1 y la suma no está validada (`outlook.validated = false`). E24 mide qué motivos
tienen información y si la lectura completa anticipa algo.

## Código medido (fijado por contenido)
`analyzeMarket(velas, símbolo, temporalidad, mayores)` sin cambios. sha256 de los archivos:

    fd9a511348fb3abbd8a94a43a633e1224ce1065294b44a65fb79ad297176903c  portal/lib/analyzer.ts
    2f9a97d4d8aa91b6973844a9a2c574a709b1741ff53231b8633b460eade5d411  portal/lib/chartAnalysis.ts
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

## Hipótesis y unidades (16 pruebas)
- H1, doce motivos, una prueba cada uno: (1) tendencia de la temporalidad, (2) tendencia diaria, (3) tendencia
  semanal, (4) tendencia mensual, (5) pendiente de las últimas 60 velas, (6) estructura de giros, (7) ruptura
  del último giro, (8) divergencia de RSI, (9) reparto de volumen, (10) posición contra el precio más
  negociado, (11) empuje de patrones, (12) líneas de tendencia (los motivos cuyo texto empieza con "Línea de"; si en una
  evaluación hay dos con signos opuestos, esa evaluación no cuenta para esta unidad). El motivo se identifica por el prefijo de su texto en `outlook.reasons`.
  Predicción: el signo del motivo (los neutros no cuentan). Estadístico: IC de Spearman entre el signo y el
  retorno de referencia. Se informa además el EV neto de operar el signo (costo 0,25 %), sin usarlo para decidir.
- H2, una prueba: lado de `outlook.lean` (neutral no opera). Estadístico: EV neto por operación con costo
  0,25 % ida y vuelta sobre el retorno de referencia.
- H3, una prueba (escenarios alcista y bajista juntos): en cada evaluación, para cada escenario cuyo texto no
  dice "se mantiene", se espera hasta 20 velas a que una vela cierre más allá de `triggerPrice`. Si ocurre,
  entrada a la apertura siguiente; salida al tocar `target`, o al tocar el nivel de ruptura menos (más, en
  el bajista) 1 ATR de 14 velas medido en la vela evaluada, o a las 20 velas de la entrada; si una vela toca
  los dos, cuenta la salida en contra. Estadístico: EV neto por operación con costo 0,25 %.

- H4, una prueba: ¿la ruptura con retesteo anticipa mejor que la ruptura sola? Sobre las evaluaciones donde
  `drawing.trendlines` tiene una línea en estado "ruptura" o "retesteo", el retorno de referencia se firma
  según el sentido de la ruptura (soporte roto: hacia abajo; resistencia rota: hacia arriba). Estadístico:
  media del retorno firmado de las de "retesteo" menos la de las de "ruptura". Mínimo 100 casos en cada grupo.
- H5, una prueba: ¿más toques hacen más fuerte la línea? Sobre las evaluaciones con una línea "vigente", el
  retorno de referencia se firma a favor de la línea (soporte: hacia arriba; resistencia: hacia abajo).
  Estadístico: IC de Spearman entre la cantidad de toques (`touches.length`) y el retorno firmado.

- H4 y H5, casos con dos líneas: cada línea que cumple la condición es una observación; si en una evaluación
  las dos líneas cumplen, entran las dos. Las evaluaciones seguidas de una misma línea o ruptura están
  correlacionadas: de eso se ocupa el bootstrap en bloques de un día.

## Períodos
- Desarrollo: 2021-03-01 a 2024-06-30.
- Holdout: 2024-07-01 a 2026-12-08. Es el mismo período que E23 dejó sellado y sin abrir. Se abre una sola
  vez, solo para las unidades que pasen desarrollo. Si se ajusta algo después, queda invalidado para esta familia.

## Criterio estadístico
- p unilateral (estadístico ≤ 0) por bootstrap en bloques de un día, 2000 repeticiones.
- Benjamini-Hochberg q = 0,05 sobre las 16 pruebas. Muestra mínima n ≥ 100 por unidad; con menos, la unidad
  se informa como "insuficiente" y no pasa.
- Línea de base: E23 (score contextual IC −0,017; dirección de la proyección sin ventaja) y azar.

## Aceptación y qué se hace con el resultado
- Un motivo "informa" si pasa BH en desarrollo con IC > 0 y en holdout tiene n ≥ 100, IC > 0 y p < 0,05.
- H2 y H3 se aceptan si en desarrollo pasan BH con EV neto > 0 y PF > 1, y en holdout tienen n ≥ 100,
  EV neto > 0, PF > 1 y p < 0,05.
- H4 y H5 se aceptan si en desarrollo pasan BH con estadístico > 0 y en holdout tienen la muestra mínima,
  estadístico > 0 y p < 0,05. Si H4 pasa, en la suma la ruptura con retesteo pesa 2 y la ruptura sola 1;
  si H5 pasa, una línea rota o con ruptura falsa pesa 2 cuando tenía 3 toques o más y 1 con menos. Si no pasan, la interfaz deja de sugerir que el retesteo o los toques
  dan más fuerza y los muestra solo como descripción.
- Consecuencia operativa, fijada de antemano: los motivos que no informan salen de la suma y se muestran
  como contexto; los que informan se ponderan por su IC medido en desarrollo; la interfaz pasa a mostrar la
  frecuencia medida de la lectura. Si nada pasa, la lectura queda como dibujo descriptivo, rotulada
  "sin validar", y no se usa para abrir posiciones.

## Estado
Ejecutado el 2026-12-09 18:02 UTC sobre desarrollo, en el navegador de Nelson. 0 de 16 pruebas pasan; holdout sin abrir.
Resultados: `engine/docs/resultados-e24-lectura-chartista-20261209.md`. Los archivos fijados por hash arriba son los
que se midieron; los cambios posteriores (consecuencia preregistrada y corrección de `trendOf`) no están medidos.

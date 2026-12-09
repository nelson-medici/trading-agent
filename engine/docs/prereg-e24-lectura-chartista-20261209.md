# Preregistro E24: ¿qué indicadores de la lectura chartista anticipan el movimiento?

Fecha de registro: 2026-12-09 (antes de medir). Autor: Claude (hilo de rediseño de Analizar y Patrones).

## Por qué
Nelson pidió que Analizar proyecte el comportamiento del gráfico como lo hace un analista técnico: giros,
zonas, niveles, patrones, temporalidades mayores, y que se elija "el indicador más indicado" por evidencia.
El portal ya dibuja esa lectura (`portal/lib/analyzer.ts`, campo `outlook`, y `portal/lib/chartAnalysis.ts`).
Hoy cada motivo pesa 1 y la suma no está validada (`outlook.validated = false`). E24 mide qué motivos
tienen información y si la lectura completa anticipa algo.

## Hipótesis
- H1 (por motivo): el signo de cada motivo anticipa el signo del retorno a 20 velas.
- H2 (lectura completa): cuando la lectura dice "alcista" o "bajista", el precio va hacia ese lado
  con retorno neto positivo después de costos.
- H3 (escenarios): cuando se activa el escenario (cierre más allá del nivel de ruptura), el precio toca
  el objetivo antes de volver a cruzar el nivel en contra por más de 1 ATR.

## Definiciones (fijas)
- Código medido: `analyzeMarket` tal como queda en el commit que acompaña este preregistro, sin cambios.
- Motivos (unidades de H1): tendencia de la temporalidad, tendencia diaria, tendencia semanal, pendiente de
  las últimas 60 velas, estructura de giros, ruptura del último giro, divergencia de RSI, reparto de volumen,
  posición contra el precio más negociado, empuje de patrones. 10 unidades.
- Universo: BTC ETH SOL XRP BNB DOGE ADA LINK AVAX LTC contra USDT, spot Binance, velas de 1h y 4h.
- Muestreo: ventana móvil de 500 velas, una evaluación cada 20 velas (sin solapar horizontes).
- Predicción H1: signo del motivo (los neutros no cuentan). Acierto: retorno a 20 velas con el mismo signo.
  Métrica: IC de Spearman entre el signo y el retorno, y EV neto de operar el signo.
- Predicción H2: lado de `outlook.lean` (neutral no opera). Entrada a la apertura de la vela siguiente,
  salida a las 20 velas. Costo 0,25 % ida y vuelta.
- H3: se evalúa sobre los escenarios alcista y bajista de cada evaluación, ventana de 20 velas desde la activación.
- Temporalidades mayores: se construyen agregando las mismas velas (sin datos posteriores a la vela evaluada).

## Períodos
- Desarrollo: 2021-03-01 a 2024-06-30.
- Holdout: 2024-07-01 a 2026-12-08. Es el mismo período que E23 dejó sellado y sin abrir. Se abre una sola
  vez, solo para las unidades que pasen desarrollo. Si se ajusta algo después, queda invalidado para esta familia.

## Criterio estadístico
- p unilateral por bootstrap en bloques de un día. Benjamini-Hochberg q = 0,05 sobre las 12 pruebas
  (10 motivos + H2 + H3). Muestra mínima n ≥ 100 por unidad.
- Línea de base: E23 (score contextual IC −0,017; dirección de la proyección sin ventaja) y azar (50 %).

## Aceptación y qué se hace con el resultado
- Un motivo "informa" si pasa BH en desarrollo con IC > 0 y repite el signo en holdout.
- H2 se acepta si EV neto > 0 y PF > 1 en desarrollo (BH) y en holdout.
- Consecuencia operativa, fijada de antemano: los motivos que no informan salen de la suma y se muestran
  como contexto; los que informan se ponderan por su IC medido; la interfaz pasa a mostrar la probabilidad
  medida de la lectura. Si nada pasa, la lectura queda como dibujo descriptivo, rotulada "sin validar",
  y no se usa para abrir posiciones.

## Estado
Sin ejecutar. La nube no llega a Binance: se corre en el navegador de Nelson o en la notebook, como E23.

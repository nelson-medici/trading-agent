# Preregistro E23 · ¿Tienen borde los patrones y el "Analizar" que muestra el portal?

Escrito 2026-12-09 ~10:45 UTC (la hora real es la del commit), ANTES de bajar o mirar los datos que lo evalúan.
Lo único corrido antes fue una prueba de humo del arnés sobre una caminata aleatoria sintética (sin datos reales).
Código: `research/e23/e23.ts` → `e23.bundle.js` (navegador, data-api.binance.vision). Usa SIN MODIFICAR los detectores
del portal en main c7c90ae: `portal/lib/chartPatterns.ts`, `candlePatterns.ts`, `analyzer.ts`, `projection.ts`.

## Motivo
Los botones "Analizar" y "Patrones" de /charts muestran veredictos (BUY/SELL), "confianza %" y "tasas base" que nunca
se midieron. Antes de rediseñarlos hay que saber qué de lo que dibujan predice algo después de costos.

## Hipótesis
H1: al menos una unidad (patrón chartista × sesgo, patrón de vela × sesgo, acción de Analizar, dirección de la
proyección) tiene EV neto > 0 y PF > 1 después de costos. H0: ninguna.
H2: el "contextual score" de Analizar ordena los resultados (IC de Spearman > 0).
H3: la banda de la proyección contiene el cierre a 20 velas ~2 de cada 3 veces (calibración).

## Datos y particiones
- Binance spot 1h, 2021-01-01 → 2026-12-08; 4h agregado desde 1h (bloques UTC completos).
- 10 monedas: BTC ETH SOL XRP BNB DOGE ADA LINK AVAX LTC (sesgo de supervivencia conocido, a favor).
- Desarrollo: entradas 2021-03-01 → 2024-06-30. Holdout: 2024-07-01 → 2026-12-08, sellado para esta familia.
  Advertencia: ese período ya se abrió para otra familia (C2-L, E19b); para estas reglas no se miró.
- Ventana: las últimas 500 velas cerradas (default del portal), recalculada en cada vela (sin mirar adelante).

## Definición de evento y de resultado
Entrada siempre a la apertura de la vela siguiente a la señal. Costo 0,25 % ida y vuelta (igual que E19).
- A. Patrones (botón Patrones): `detectChartPatterns`. Evento = primera vela en que una instancia
  (nombre, sesgo, rango temporal de sus líneas) aparece con estado "confirmed" (no lo estaba en la vela anterior y
  nunca se registró). Dirección = sesgo. Salida = stop o target del propio patrón (si se tocan ambos en la misma
  vela, cuenta el stop) o cierre a las 48 velas. Si el patrón no trae stop y target coherentes con el precio de
  entrada se cuenta como "no operable" y se informa aparte. Subconjunto descriptivo "fresco": último pivote ≤ 30 velas.
- B. Velas: `detectCandlePatterns(…, 15)` con fuerza ≥ 2 en la última vela. Salida al cierre de la vela 12.
- C. Analizar: `analyzeMarket`. Evento = la acción pasa a BUY o a SELL (distinta de la vela anterior). BUY = largo,
  SELL = corto. Salida al cierre de la vela 12. Score: cada 6 velas, si el sesgo no es neutral, se guarda
  (contextScore.total, retorno con signo a 12 velas).
- D. Proyección: `computeProjection(…, 20, 60)` cada 5 velas. Cobertura = cierre de la vela 20 dentro de
  [endLower, endUpper]. Dirección up/down = largo/corto hasta el cierre de la vela 20.
Acierto = retorno neto > 0. Métricas por unidad: n, % acierto con IC95 de Wilson, ganancia media, pérdida media,
EV neto por trade, profit factor; desglose 1h / 4h (descriptivo).

## Estadística y criterio
- Unidad de prueba = (tipo × sesgo), juntando monedas y las dos temporalidades. Elegible si n ≥ 100 en desarrollo.
- p unilateral (media neta ≤ 0) por bootstrap de días UTC (bloques, 2000 réplicas, semilla fija).
- Benjamini-Hochberg q = 0,05 sobre TODAS las unidades elegibles (patrones + velas + A:BUY + A:SELL + R:up + R:down).
- Pasa desarrollo: EV neto > 0, PF > 1 y sobrevive BH. Lo que pase (máx. 3) se evalúa UNA vez en el holdout con
  p < 0,05/k. Si se ajusta algo después, el holdout queda invalidado para la familia.
- H2: IC > 0 con p < 0,05 (bootstrap de semanas). H3: "calibrada" si la cobertura cae en 60–73 %.
- Baseline: EV neto ≈ −0,25 % (entrar al azar paga el costo); KPI del score actual 21,7 %.

## Qué se hace con el resultado (decidido antes de verlo)
- Unidad que pasa desarrollo y holdout → se muestra como "validada" y pasa a sombra prospectiva.
- Unidad que no pasa → en el portal deja de mostrarse como señal: sin "confianza %", sin BUY/SELL; queda como
  dibujo descriptivo opcional con su estadística medida (n, acierto, EV neto) a la vista.
- Los números medidos reemplazan a las "tasas base" y "confianza" inventadas, pasen o no.
- Si nada pasa, Analizar deja de emitir BUY/SELL y pasa a mostrar contexto + evidencia medida + NO TRADE.

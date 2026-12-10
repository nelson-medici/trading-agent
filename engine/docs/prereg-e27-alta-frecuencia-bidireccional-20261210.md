# Preregistro E27 · Alta frecuencia bidireccional con contexto top-down (2026-12-10)

Registrado 2026-12-10 (commit 4a85aa4, 04:07 UTC), ANTES de descargar datos o correr nada. Pedido de Nelson (10/12): "el sistema no opera";
quiere operaciones diarias, ganando en baja (cortos) y en alza. Meta temporal: EV neto > 0 y PF > 1 después de costos.

## Hipótesis
H27: en cripto, operar SOLO a favor del régimen del activo (diario + 4h) y entrar en el retroceso intradía de 5m con orden
límite (maker) produce EV neto positivo con varias operaciones por día en el universo. Control: lo mismo sin filtro de
régimen (ambos lados). Se compara también continuación (ruptura) vs retroceso.

Prior honesto: bajo. E14/E15/E16/E19/LAB-1M no encontraron borde bruto intradía con precio solo. Lo nuevo acá es la
combinación régimen top-down + lado corto + costo maker de perps + salida asimétrica medida por grilla.

## Datos y períodos
- Velas 5m spot de data-api.binance.vision (proxy de precio del perp). 1h/4h/1d se agregan desde 5m (sin velas abiertas).
- Universo fijo (12): BTC ETH SOL XRP BNB DOGE ADA LINK AVAX LTC TRX DOT.
- Calentamiento 2022-05-01 → 2022-12-31 (no se evalúa). Desarrollo: entradas 2023-01-01 → 2024-12-31.
- HOLDOUT sellado: 2025-01-01 → 2026-12-08. No se descarga hasta elegir candidatos. Una sola evaluación; se registra el acceso.

## Régimen (solo velas cerradas)
- R1 (top-down): lado +1 si cierre diario > SMA200 diaria Y cierre 4h > EMA50 4h; lado −1 si cierre diario < SMA200 diaria
  Y cierre 4h < EMA50 4h; si no, sin operación.
- R0 (control): sin filtro; la familia opera ambos lados.

## Gatillos (5m, en el lado del régimen)
- P1: retroceso a la media: largo si cierre < EMA20 − 1,0·ATR14; corto si cierre > EMA20 + 1,0·ATR14.
- P2: igual con 2,0·ATR14.
- P3: RSI(7) extremo contra el lado: largo si RSI7 < 20; corto si RSI7 > 80.
- C1: continuación: largo si cierre > máximo de las 12 velas previas; corto si cierre < mínimo de las 12 previas.
## Ejecución simulada
- Orden límite al cierre de la vela de señal, válida 3 velas; se llena solo si el precio la ATRAVIESA (low < límite en
  largo, high > límite en corto). Si no se llena, se cancela (se cuenta como señal no llenada).
- TP = a·ATR (a ∈ {0,5; 1; 2}) como límite maker (se llena solo si se atraviesa). SL = b·ATR (b ∈ {1; 2; 3}) a mercado
  (taker + slippage). Time stop 48 velas (4 h) a mercado. Si TP y SL caen en la misma vela, cuenta SL (peor caso).
- Una posición por activo a la vez. Sin apalancamiento en la medición (retorno por operación sobre el nocional).
- Costos perps VIP0: maker 0,02 %/lado, taker 0,05 %/lado + slippage 0,02 %/lado en salidas a mercado; funding 0,005 %
  fijo por operación (horizonte ≤ 4 h). Sensibilidad (no decide): costo spot 0,10 %/lado.

## Grilla y estadística
- 2 regímenes × 4 gatillos × 3 TP × 3 SL = 72 pruebas. Todas se registran en trial_registry.jsonl.
- Estadístico: retorno neto medio por día (suma diaria de retornos netos del universo / días), t-test de un lado sobre la
  serie diaria (corrige dependencia intradía). BH q = 0,05 sobre las 72.
- Se reportan siempre: n, operaciones/día, acierto, ganancia media, pérdida media, acierto de equilibrio, EV neto por
  operación, PF, IC 95 % del EV diario.

## Criterio de aceptación en desarrollo (todos)
1. Pasa BH. 2. PF neto > 1,10. 3. ≥ 3 operaciones/día en el universo. 4. EV neto > 0 en 2023 y en 2024 por separado.
5. EV neto > 0 en ≥ 7 de 12 monedas.
## Holdout
- A lo sumo 3 candidatas (la mejor por cota inferior del IC del EV diario en cada familia P*, C1 que cumpla 1–5).
- Una evaluación; pasa si p < 0,05/3 (Bonferroni) y PF > 1,05 con los mismos parámetros. Ajustes posteriores invalidan el
  holdout para la familia.
## Si pasa
Sandbox de perps simulado con capital virtual propio (no el pool operativo), en vivo prospectivo; promoción al pool
operativo con n ≥ 30 prospectivo, EV neto > 0 (IC95) y PF > 1,2 (regla SHADOW-ENT).
## Si no pasa
Se registra como refutado; el próximo paso es información nueva (E22 long/short, E17 microestructura), no otra grilla de
precio.

## Enmienda v1.1 (2026-12-10, commit b2a4926, 04:08 UTC, ANTES de descargar datos; pedido de Nelson 04:07 UTC)
Nelson: usar activos más chicos y volátiles donde el % de movimiento deje ganancia, y capturar tramos multi-día (BTC
42k→52k→baja) en ambos sentidos.
- Universo B (alts volátiles, se reporta aparte): NEAR INJ OP APT FIL ATOM ARB SUI. Las que listaron después de 2023-01
  (ARB 2023-03, SUI 2023-05) entran desde que tienen 200 días de diario (el filtro R1 lo exige solo; en R0 desde 30 días).
  Sesgo de supervivencia reconocido: es la lista de hoy; se compensa exigiendo el mismo criterio que el universo A.
- Familia swing (S): los mismos gatillos P1/P2/P3/C1 y la misma grilla a/b, calculados sobre velas 1h agregadas desde 5m;
  ATR14 de 1h; orden límite válida 3 velas de 1h; time stop 48 velas de 1h (2 días). Régimen igual (diario + 4h).
- Total: 2 universos × 2 marcos (5m, 1h) × 72 = 288 pruebas; BH q=0,05 sobre las 288. Criterio de aceptación igual, con
  "≥ 3 operaciones/día" reemplazado por "≥ 1 operación/día" para la familia swing y "≥ 5 de 8 monedas" en el universo B.
- Holdout: a lo sumo 3 candidatas en total (Bonferroni /3), igual que antes.

## Enmienda v1.2 (2026-12-10, commit 919be2e, 04:10 UTC, ANTES de descargar datos; pedido de Nelson 04:09 UTC)
Nelson quiere un enrutador activo × temporalidad (cada activo opera en el marco donde mejor se comporta) y sesgo diario por
la apertura de NY.
- Prueba RT (enrutador walk-forward), una por universo (2 pruebas más; BH sobre 290): para cada moneda se elige, con datos
  de 2023 SOLAMENTE, la configuración (de las 144 del universo: 5m y 1h) con mayor EV neto 2023 entre las que tengan
  n ≥ 30 y EV > 0; si ninguna, la moneda no opera. Se evalúa la cartera resultante en 2024 (serie diaria de 2024, t-test
  de un lado). Acepta si pasa BH y PF 2024 > 1,10 y ≥ 1 operación/día. Para el holdout se re-elige con 2023–2024 y se
  evalúa una vez en 2025–2026 (cuenta como una de las 3 candidatas).
- Sesgo por apertura de NY: ya medido (ORB NY perdió en vivo; LAB-1M orb short +0,12 % maker n32 en observación). No se
  suma a esta grilla; queda en LAB-1M/fade NY con revisión 2026-12-31.
- El "holdeo" de BTC en 1d lo cubre Core (core_accum, E26); no entra en esta grilla.

# E34M · Initial balance de NY con entrada maker en el retesteo · preregistro (2026-12-20, semanal W51)

## Origen y por qué
- E34 H2 (IB NY por tercios, stop de entrada a mercado): la dirección se cumple (53,4 %, n 2773, p ≈ 0,0003) y el EV bruto es
  +0,14 %, pero no cubre 0,15 % de costos taker (EV neto −0,011 %, dev 2020-01→2023-06). Ver
  `knowledge/claude/resultados-e34-aperturas-asia-ny-20261215.md`. Holdout 2023-07→2026-12 de la familia E34 sin abrir.
- Semanal W51: en el scoring vivo, las predicciones creadas 12–18 UTC (sesión NY) aciertan más que el resto en los dos
  períodos (≤ W50 30,7 % vs 23,3 %; W51 44,6 % vs 34,8 %, ambos pasan BH en 102 pruebas). Es la única celda que repite signo.
- Hipótesis E34M: si la dirección del IB es real, entrar con orden límite (maker) en el retesteo del borde del IB, después de
  la ruptura, baja el costo de ~0,15 % a ~0,10 % y mejora el precio de entrada lo suficiente para que el EV neto sea > 0.
  Riesgo conocido que el test debe medir: selección adversa (el límite se llena justo en las rupturas que fallan).
- El dato de desarrollo de H2 ya se vio; E34M es una regla nueva, fijada acá antes de mirar sus resultados.

## Regla (fija)
Datos: velas 5m de perpetuos USDT-M de Binance (data.binance.vision), BTC, ETH, SOL, BNB, XRP. Días hábiles (lun–vie) de NY,
horario America/New_York con DST.
1. IB = velas 09:30–10:25 NY (cierre 10:30). Requiere ≥ 11 velas. H = máximo, L = mínimo, mid = (H+L)/2.
2. Lado: cierre de la vela 10:25 en el tercio alto del IB → largo; tercio bajo → corto; tercio medio → no opera.
3. Ruptura: primera vela 5m entre 10:30 y 14:55 NY (inclusive, por apertura) que CIERRA > H (largo) o < L (corto).
   Sin ruptura → no opera.
4. Orden límite en H (largo) / L (corto), activa desde la vela siguiente a la ruptura hasta la vela de 15:25 NY inclusive.
   Llenado conservador: solo si una vela opera estrictamente a través del precio (low < H para largo, high > L para corto).
   Precio de llenado = H / L (sin mejora por apertura). Sin llenado → no opera.
5. Stop a mercado en mid. En la vela del llenado, si low ≤ mid (largo) / high ≥ mid (corto) → se asume stop en la misma vela
   (lo peor). En velas siguientes, salida en mid o en la apertura si abre más allá (gap).
6. Salida por tiempo: cierre de la vela 15:55 NY (16:00).
7. E34M-TD: igual, solo cuando el régimen diario de la moneda (cierre de AYER vs su SMA100 de ayer, sin look-ahead) coincide
   con el lado.

## Costos
Entrada maker 0,02 % + salida taker 0,05 % + deslizamiento de salida 0,03 % = 0,10 % por operación (sobre nocional).
Sensibilidad informativa (no decide): 0,15 %. Funding no se cobra (operación intradía < 8 h; se declara como limitación).

## Métricas
Unidad: operación; acierto = retorno neto > 0. Reporte: n, cobertura (operaciones / (días hábiles × 5)), tasa de llenado
(llenadas / rupturas), acierto, EV bruto y neto, IC95 bootstrap (10.000, semilla 34), PF, p = P(media bootstrap ≤ 0), por
moneda y por año. Selección adversa: EV que habría tenido una entrada taker en el cierre de la vela de ruptura, separado en
rupturas llenadas vs no llenadas.
Baselines: no operar (EV 0) y E34 H2 taker en el mismo período (EV neto −0,011 % dev).

## Criterios
- Desarrollo 2020-01-01 → 2023-06-30 (una corrida). Pasa si n ≥ 150, EV neto > 0, PF > 1,10, p < 0,0042 (Bonferroni sobre
  la familia E34: 10 ensayos previos + 2 nuevos) y ≥ 3/5 monedas con EV neto > 0.
- Solo los que pasen desarrollo abren holdout 2023-07-01 → 2026-12-14, una vez, con registro en holdout_access.log.
  Pasa holdout si EV neto > 0, PF > 1,10, p < 0,025 (Bonferroni 2) y ≥ 3/5 monedas positivas.
- Si pasa holdout: libro en el sandbox virtual (sombra prospectiva) vía compuerta. Nunca directo al portafolio operativo.
- Si no pasa: la familia "IB NY" queda cerrada para entradas en el borde; se registra como refutado.
- Todos los ensayos (también los fallidos) van a engine/docs/trial_registry.jsonl.

## Ejecución
Script de investigación en la nube (la nube llega a data.binance.vision por S3; ver e33). Código en
`/mnt/project-files/research/e34m/`. Revisión del código y del resultado por un validador independiente de solo lectura antes
de registrar el veredicto.

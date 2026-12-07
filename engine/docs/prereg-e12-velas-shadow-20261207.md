# E12 — Patrones de velas en 5m/15m, validación prospectiva en sombra (preregistro)

Escrito: 2026-12-07 05:05 UTC, **antes de registrar ninguna señal**. Pedido de Nelson (07/12): "prendamos el scalping
automático otra vez y lo usás para validar si las predicciones de visualización de velas se cumplen".

## Antecedentes (no repetir)
- `claude/anticipation-study-20261203.md`: 61 patrones TA-Lib en 1h/4h/1d, 602.945 apariciones, acierto de sentido
  47–49 %, 0 de 130 combinaciones sobreviven FDR. Retrospectivo.
- `claude/microflow-study-20261203.md`: flujo agresor 1m, AUC 0,52–0,54 (signo de reversión), la regla de continuación
  pierde incluso en bruto.
- Scalper en sesiones: 66 trades, 6 ganadores; pool 100 → 82,5 USD.

Lo **no probado**: forma de velas en 5m y 15m, y ningún patrón de velas **prospectivamente**. E12 cubre eso.
Expectativa a priori (declarada): la mayoría de los patrones no superará la base; los costos taker superan el ATR de 5m
en los activos grandes.

## Hipótesis
H1 (información): para algún patrón × marco, la probabilidad de tocar el objetivo antes que el stop (R = 1) es mayor que
la tasa base incondicional de la misma dirección, en el mismo símbolo, marco y período.
H2 (economía): para algún patrón × marco, el EV neto por señal es > 0 con costo taker.

## Universo y datos
- Símbolos: watchlist del scalper al 07/12 (14): BTC ETH SOL BNB XRP DOGE AVAX LINK SUI NEAR HYPE INJ RENDER WLD /USDT.
- Marcos: 5m y 15m. Velas de Binance spot por API pública (sin key). Solo velas **cerradas**.
- Período: desde la primera corrida del registrador hasta la evaluación.

## Patrones (definición fija; t = última vela cerrada)
Notación: O,H,L,C; body = |C−O|; rng = H−L; uw = H − max(O,C); lw = min(O,C) − L; ATR = ATR14 Wilder del marco en t;
prev5 = C[t−1]/C[t−6] − 1. Alcista = C>O.

| Patrón | Dir | Regla |
|---|---|---|
| ENGULF_BULL | long | t−1 bajista, t alcista, O[t] ≤ C[t−1], C[t] ≥ O[t−1], prev5 < 0 |
| ENGULF_BEAR | short | espejo: t−1 alcista, t bajista, O[t] ≥ C[t−1], C[t] ≤ O[t−1], prev5 > 0 |
| HAMMER | long | rng ≥ 0,5·ATR, lw ≥ 2·body, uw ≤ 0,3·rng, prev5 < 0 |
| SHOOTING_STAR | short | rng ≥ 0,5·ATR, uw ≥ 2·body, lw ≤ 0,3·rng, prev5 > 0 |
| MORNING_STAR | long | t−2 bajista con body ≥ 0,5·ATR; body[t−1] ≤ 0,3·body[t−2]; t alcista con C[t] > (O[t−2]+C[t−2])/2 |
| EVENING_STAR | short | espejo: t−2 alcista con body ≥ 0,5·ATR; body[t−1] ≤ 0,3·body[t−2]; t bajista con C[t] < punto medio del cuerpo de t−2 |
| THREE_SOLDIERS | long | t−2, t−1, t alcistas; C creciente; O[i] dentro del cuerpo de i−1 (O[i−1] ≤ O[i] ≤ C[i−1]); body[i] ≥ 0,5·rng[i] |
| THREE_CROWS | short | espejo: tres bajistas, C decreciente, O[i] dentro del cuerpo de i−1, body ≥ 0,5·rng |
| PIN_LOW | long | forma HAMMER (sin condición prev5) y L[t] = mínimo de L[t−19..t] |
| PIN_HIGH | short | forma SHOOTING_STAR (sin prev5) y H[t] = máximo de H[t−19..t] |

ATR con al menos 30 velas previas; sin datos suficientes no hay señal. Una vela puede disparar varios patrones: cada uno es
una predicción separada.

## Predicción, resolución y acierto
- Registro: al cerrar t, antes de la apertura de t+1 en lo posible. Si se registra > 1 vela tarde, `late = true`
  (se informa aparte; la evaluación principal excluye las tardías).
- Entrada: apertura de t+1. Barrera: b = ATR[t]. Objetivo = entrada + d·b, stop = entrada − d·b (d = +1 long, −1 short).
- Horizonte: H = 12 velas (5m → 60 min; 15m → 3 h). Se recorren t+1..t+12 con H/L.
- Si objetivo y stop caen en la misma vela, cuenta **stop**. Vencimiento: salida al cierre de t+12.
- Resultado: +1 objetivo, −1 stop, 0 vencido. **Acierto = +1**; los vencidos cuentan como no acierto.
- Retorno bruto en la dirección: +b/entrada, −b/entrada o d·(C[t+12] − entrada)/entrada.
- Costo: 0,20 % ida y vuelta (spot taker) = principal; 0,04 % (maker) = sensibilidad.
- Resolución determinística en código desde velas públicas de Binance; los registros originales no se modifican.

## Base (baseline)
Para cada símbolo × marco, **todas** las velas del mismo período tratadas como si fueran señal long y short con la misma
regla (entrada, b = ATR, H = 12). p0(dir) = tasa de objetivo de la base; EV0 = EV neto de la base. Se compara cada patrón
contra la base de su dirección, agregando por símbolo con los pesos del patrón (mismo símbolo y período).

## Métricas por patrón × marco (20 pruebas)
n, días distintos, cobertura (señales / velas), precisión con Wilson 95 %, p0, Δ = precisión − p0, EV neto taker y maker,
profit factor, tasa de vencidos, y desglose por símbolo y por mitad temporal.

## Criterio estadístico y aceptación
- p-valor de Δ > 0 por bootstrap de bloques por **día** (10.000 réplicas, semilla 12), unilateral. Benjamini-Hochberg
  q = 0,05 sobre las 20 pruebas.
- **Informativo (H1)**: n ≥ 200 no tardías, ≥ 10 días distintos, sobrevive BH, y Δ con el mismo signo en ambas mitades.
- **Aprovechable (H2)**: Informativo + EV neto taker > 0 con límite inferior del IC 95 % (bootstrap por día) > 0.
- Si no cumple n ≥ 200 a la fecha de evaluación: **no concluyente** (no se extiende sin nuevo preregistro).
- Estrato secundario preregistrado (no cuenta para BH): señales con b/entrada ≥ 0,30 %.
- Referencia hacia el 90 %: se informa Wilson; nada se declara "90 %" sin n ≥ 200 y Wilson inferior ≥ 0,90.

## Evaluación
Única evaluación decisoria: **2027-01-07 00:00 UTC** (31 días). Antes, los informes son descriptivos y no cambian
reglas. Cambiar cualquier definición = nueva variante con preregistro propio.

## Sandbox (capital virtual independiente, no operativo)
Capital virtual USD 100 separado de los pools. Replay determinístico: cada señal no tardía abre una operación simulada
de nocional min(USD 10, equity) con las mismas reglas y costo taker, máximo una abierta por símbolo × marco a la vez
(las señales con una abierta se registran igual pero no operan). Sin transferencias a Savings (no es vertical operativa).
No toca el ledger, ni los pools, ni Binance privado. El pool scalper operativo sigue con auto-start apagado salvo
decisión explícita de Nelson.

## Implementación
`engine/src/research/candle_shadow.py` (registrador, job cada 5 min; escribe en `strategy_signals`, strategy
`e12_candle_<patrón>_<marco>`, pool `research`, metadata.shadow = true, idempotente por símbolo × marco × patrón × vela)
y `engine/scripts/candle_shadow_report.py` (resolución, base, métricas, sandbox). El evaluador de `predictions` no se toca.

## Enmienda v1.1 — 2026-12-07 05:20 UTC (antes de registrar ninguna señal; el registrador no se desplegó aún)
Aclaraciones surgidas de la revisión independiente; ninguna se basa en datos de E12 (no existen todavía):
1. Mitades: el Δ de cada mitad usa p0 de la base **de esa misma mitad** (no la del período completo). Mitad = punto medio
   temporal de [inicio, fin].
2. Solo velas cerradas también en la resolución: el informe descarta la vela en curso; una señal sin sus 12 velas
   cerradas queda pendiente y se excluye.
3. Unicidad: una señal = (símbolo, marco, patrón, apertura de t). Duplicados se descartan en la escritura (restricción
   única) y en el informe.
4. Almacenamiento: tabla propia `candle_shadow_signals` en lugar de `strategy_signals`, para no desplazar a los otros
   experimentos en el portal. Se guarda el cierre de t como referencia y el ATR; entrada, objetivo y stop se calculan con
   la apertura de t+1 en la resolución.
5. Sandbox: la exposición simultánea puede superar el capital (nocional min(10, equity realizado) por señal, sin control
   de margen); se informa la exposición máxima. Una señal que no puede resolverse por falta de velas 2·H después de t
   libera su símbolo × marco y se informa como no resoluble.
6. Doji: HAMMER/SHOOTING_STAR/PIN con cuerpo 0 disparan (lectura literal).

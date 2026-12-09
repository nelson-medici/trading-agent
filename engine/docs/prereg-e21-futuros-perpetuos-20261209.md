# Preregistro E21 · Futuros perpetuos: ¿los datos de derivados predicen la dirección? ¿paga operar largo/corto en perps?

Escrito 2026-12-09 ~09:55 UTC, antes de bajar o calcular nada de esta familia. La hora válida es la del commit.
Código: `research/e21/e21.js` (navegador, misma-origen en fapi.binance.com, solo endpoints públicos, sin claves).
Pedido de Nelson (09/12): el sistema debe poder vender y operar futuros; él cree que los datos de futuros suben el acierto.

## Contexto que condiciona el diseño
- El scalper ya simula cortos: 39 de 81 trades fueron cortos (5 G, −7,46 USD). Ir en corto no resolvió la falta de borde.
- LECCIONES: features de precio/volumen exprimidas (AUC ≤ 0,59), "el próximo salto requiere información nueva (derivados)".
  En diario cripto gana la continuación, pierde la reversión. E19 C2-S (corto 4H) EV −0,08 %.
- Costos perps Binance USDⓈ-M (VIP0): taker 0,05 %/lado, maker 0,02 %/lado (spot 0,10 %). Se usa taker + 0,02 % de
  slippage por lado = 0,14 % ida y vuelta, más el funding histórico real cobrado/pagado.

## Universo y datos
BTC ETH SOL BNB XRP DOGE ADA LINK AVAX LTC (perps USDT). Sesgo de supervivencia: listados hoy (sesga a favor).
Endpoints: `/fapi/v1/klines` (8h y 1d), `/fapi/v1/premiumIndexKlines` (8h, basis), `/fapi/v1/fundingRate`,
`/futures/data/openInterestHist`, `globalLongShortAccountRatio`, `topLongShortPositionRatio`, `takerlongshortRatio` (1h, 30 días).

## Particiones (todas las partes A y C)
- Desarrollo: 2021-01-01 → 2024-06-30 (predicciones evaluadas desde 2022-01-01 en A). Holdout: 2024-07-01 → 2026-12-08.
- Contaminación declarada: el holdout 2024-07→2026-12 ya se abrió para E19 C2-L (otra familia, precio spot 4H).
  Nada de E21 se miró en ese período. Holdout se abre UNA vez, solo para candidatos que pasen desarrollo (máx. 2 por parte).

## Parte A · valor predictivo incremental de funding y basis (confirmatoria)
- Muestra: cada barra 8h (00/08/16 UTC = liquidación de funding), por símbolo; un modelo agrupado para los 10.
- Baseline (solo precio, conocido en t): retornos previos 8h, 24h, 72h, 7d; close/SMA(150 barras 8h) − 1.
- Aumentado = baseline + futuros (conocido en t): funding liquidado en t, media de los 9 últimos funding, basis
  (cierre de premiumIndex de la barra que termina en t), media de los 3 últimos basis.
- Objetivo: signo del retorno perp de t a t+8h (A8) y de t a t+24h (A24).
- Modelo: regresión logística (L2 λ=1e-3, features estandarizadas con el set de entrenamiento), walk-forward con
  ventana expansiva desde 2021-01-01, re-ajuste cada 30 días; sin datos de t+ en el entrenamiento (embargo 24h).
- Métrica: ΔAUC = AUC(aumentado) − AUC(baseline) fuera de muestra; también acierto direccional de cada uno.
  p unilateral (ΔAUC ≤ 0) por bootstrap de bloques de 7 días (1000 réplicas).
- Prueba económica: posición = signo(p_aum − 0,5) si |p_aum − 0,5| ≥ 0,03, si no plano; se mantiene 8h (A8-T) o 24h
  (A24-T, sin superposición: una decisión cada 24h a las 00 UTC). Costos perps + funding. EV por trade, PF, p bootstrap.
- Familia A = 4 pruebas (A8, A24, A8-T, A24-T), BH q = 0,05.
- Pasa desarrollo: predictivas → ΔAUC > 0, p sobrevive BH y acierto aumentado > 50 %; económicas → EV > 0, PF > 1,
  p sobrevive BH. Holdout: mismas condiciones con p < 0,05/k.

## Parte C · estrategias largo/corto diarias en perps (confirmatoria)
Señal con el cierre diario d, posición durante el día d+1 (sin look-ahead). Nocional 1x por símbolo (margen aislado =
nocional; liquidación de un corto si el máximo intradía sube ≥ 100 % sobre la entrada → pérdida −100 %).
- C1: signo del retorno de 20 días (largo si > 0, corto si < 0).
- C2: cierre vs EMA50 diaria (largo arriba, corto abajo).
- C3: solo cortos de C2 (plano arriba de la EMA50). Responde "ganar en la baja".
- C4: Donchian 20/10 largo y corto (entra al romper máximo/mínimo de 20 días, sale al romper el extremo opuesto de 10).
Costos: rotación × 0,07 %/lado + funding real (largos pagan funding positivo, cortos lo cobran).
Métricas: por trade (n, % ganadores con IC95 Wilson, ganancia y pérdida media, EV neto, PF); portafolio igual
ponderado de 10 símbolos por día (media, Sharpe, máx DD, compuesto); benchmark comprar y mantener perps largos (con
funding). Reporte separado 2026 (régimen actual).
p unilateral (media diaria del portafolio ≤ 0) por bootstrap de bloques de 7 días (2000 réplicas).
- Pasa desarrollo: media > 0, p sobrevive BH q=0,05 sobre 4, PF > 1, máx DD < 60 %.
- Holdout (una vez, hasta 2): media > 0, p < 0,05/k, PF > 1, DD < 60 %.

## Parte B · OI, long/short ratio y flujo taker, últimos 30 días (exploratoria, siempre preliminar)
Features 1h: cambio de OI 1h y 24h, ratio long/short global, ratio de posiciones top traders, ratio compra/venta taker,
y sus cambios 24h. Objetivo: retorno t → t+4h. IC de Spearman agrupado; p por bootstrap de bloques de 1 día; BH q=0,05.
Un solo régimen (bajista) y ~720 h por símbolo: nada de B autoriza operar. Si alguna sobrevive, pasa a sombra
prospectiva (el book_recorder ya graba funding/OI, PR #10).

## Si algo pasa
Integración por la compuerta (tests + validador) como sombra prospectiva sin capital en el modo perp del simulador; con
evidencia prospectiva neta de costos, propuesta de asignación en el portafolio operativo. Si nada pasa, se registra
refutado y el modo perp queda como capacidad (costos más bajos que spot) sin estrategia asignada.

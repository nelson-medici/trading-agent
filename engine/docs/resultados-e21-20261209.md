# Resultados E21 · Futuros perpetuos · 2026-12-09

Preregistro: `prereg-e21-futuros-perpetuos-20261209.md` (commit 3127b9a, 09:41 UTC, antes de bajar datos).
Código: `research/e21/` (navegador en la PC de Nelson, misma-origen en fapi.binance.com, endpoints públicos).
Datos: 10 perps USDT (BTC ETH SOL BNB XRP DOGE ADA LINK AVAX LTC), 2020-09 → 2026-12-08: velas 8h y 1d,
premium index 8h, funding completo. Costo 0,07 %/lado (taker 0,05 + slippage 0,02) + funding real.
Holdout 2024-07 → 2026-12 NO abierto (nada pasó desarrollo).

## Parte A · funding y basis como información nueva · REFUTADA (desarrollo 2022-01 → 2024-06, n 27.360 por horizonte)
| horizonte | AUC solo precio | AUC precio + futuros | ΔAUC | p | acierto precio | acierto + futuros |
|---|---|---|---|---|---|---|
| 8h | 0,5281 | 0,5262 | −0,0020 | 0,986 | 51,8 % | 51,6 % |
| 24h | 0,5264 | 0,5251 | −0,0014 | 0,805 | 51,1 % | 51,3 % |
Económicas (operar el signo del modelo aumentado si |p−0,5| ≥ 0,03):
A8-T n 1546, 53,8 % gan (51,3–56,3), gan. media +2,80 %, pérd. media −3,07 %, EV +0,087 %, PF 1,06, p 0,33.
A24-T n 1549, 53,3 % (50,8–55,7), +3,73 / −4,49 %, EV −0,113 %, PF 0,95, p 0,64. 0/4 sobreviven BH.
Lectura: funding y basis no agregan nada a lo que el precio ya dice a 8–24 h.

## Parte C · largo/corto diario en perps · REFUTADA (desarrollo 2021-01 → 2024-06, 1277 días)
| cand | trades | % gan (IC95) | gan. media | pérd. media | EV/trade | PF | media diaria | Sharpe | DD comp. | p |
|---|---|---|---|---|---|---|---|---|---|---|
| C1 signo 20d L/S | 1294 | 34,9 (32,4–37,6) | +18,3 % | −6,2 % | +2,34 % | 1,58 | +11,6 pb | 0,66 | 68 % | 0,113 |
| C2 EMA50 L/S | 920 | 21,1 (18,6–23,8) | +34,5 | −5,0 | +3,36 | 1,86 | +16,9 | 0,87 | 75 % | 0,054 |
| C3 solo cortos bajo EMA50 | 463 | 23,5 (19,9–27,6) | +15,1 | −5,1 | −0,37 | 0,91 | −5,8 | −0,35 | 71 % | 0,749 |
| C4 Donchian 20/10 L/S | 319 | 39,8 (34,6–45,3) | +38,6 | −12,5 | +7,85 | 2,05 | +15,3 | 0,94 | 61 % | 0,032 |
| comprar y mantener perps | – | – | – | – | – | – | +26,2 | 1,14 | 79 % | 0,020 |
BH q 0,05 sobre 4: el menor p (0,032) no llega a 0,0125; además todos con DD > 60 %. Ninguno le gana a comprar y
mantener en ese período. C3 (vender en la baja, solo cortos) pierde: −0,37 %/trade.
Corrección de código antes de concluir: la primera corrida sumaba el PnL diario del portafolio como fracción del precio
de entrada (no "igual ponderado por día" como dice el preregistro); se corrigió a retorno diario rebalanceado. Primera
corrida: p 0,06 / 0,19 / 0,64 / 0,06; tampoco pasaba. Trades idénticos en ambas.

## Parte B · OI, long/short ratio, flujo taker (exploratoria, 29 días 1h, n 6670, objetivo t→t+4h)
| feature | IC Spearman medio | p (bootstrap por día) | BH |
|---|---|---|---|
| ratio long/short global (cuentas) | −0,105 | 0,007 | pasa |
| ratio long/short top traders (posiciones) | −0,076 | 0,007 | pasa |
| cambio 24h del ratio global | −0,068 | 0,060 | no |
| OI 1h / 24h, flujo taker y sus cambios | −0,05 a +0,02 | ≥ 0,23 | no |
Lectura: cuando la multitud está cargada de largos, el precio de las 4 h siguientes tiende a bajar (contrarian).
PRELIMINAR: un solo régimen bajista de 29 días; el ratio es un nivel lento y puede estar mezclado con la tendencia
(la multitud compra mientras cae). Nada de esto autoriza operar.

## Además (descriptivo, laboratorio 1m del 09/12, 1716 señales)
Con costo perp (0,14 % taker ida y vuelta en lugar de 0,20 %), solo el ORB corto queda apenas positivo (+1,8 pb taker,
n 32); el resto sigue negativo. Los perps bajan el costo pero no crean borde.

## Decisiones
- Modo perp del simulador (rama feat/perp-sim, validador APPROVE): capacidad disponible, default spot, sin estrategia asignada.
- Siguiente: E22 = test histórico del ratio long/short con el archivo de métricas de data.binance.vision (5m desde
  2021+), preregistrado, con holdout; en paralelo sombra prospectiva del ratio global horario.

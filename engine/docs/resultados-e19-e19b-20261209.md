# Resultados E19 / E19b · 2026-12-09 (noche)

Preregistros: `prereg-e19-menos-trades-mas-grandes-20261209.md` (commit 133c3f2) y
`prereg-e19b-tendencia-4h-confirmacion-20261209.md` (commit 4867e7c), ambos antes de mirar los datos que evalúan.
Código: `research/e19/e19.js` (navegador, data-api.binance.vision). Datos: Binance spot 15m/1h, 2021-01-01 → 2026-12-08.
Costo 0,25 % ida+vuelta. EV = retorno neto medio por trade a tamaño fijo. p = bootstrap unilateral por día.

## E19 · desarrollo (2021-03 → 2024-06, BTC ETH SOL XRP BNB DOGE ADA LINK AVAX LTC) · NINGUNO PASA BH
| candidato | n | % gan (IC95) | gan. media | pérd. media | EV neto | PF | p |
|---|---|---|---|---|---|---|---|
| A-L2 cascada 4H→1H→15M long 2R | 3320 | 34,1 | +2,47 % | −1,61 % | −0,216 % | 0,80 | 1,00 |
| A-L3 idem 3R | 3042 | 26,8 | +3,70 | −1,61 | −0,183 | 0,84 | 0,998 |
| A-S2 cascada short 2R | 3188 | 35,9 | +2,32 | −1,59 | −0,189 | 0,81 | 0,999 |
| A-S3 idem 3R | 2982 | 28,4 | +3,51 | −1,59 | −0,143 | 0,87 | 0,966 |
| B8 checklist 8 puntos | 9 | 44,4 | +2,57 | −3,84 | −0,991 | 0,54 | 0,79 |
| B6 checklist (gatillo + 5/7) | 177 | 37,9 | +3,21 | −2,61 | −0,406 | 0,75 | 0,92 |
| C1 momentum del scalper en 15m | 11550 | 35,8 | +2,82 | −1,95 | −0,244 | 0,81 | 1,00 |
| C2-L tendencia 4H Donchian20+EMA200 long, trailing 3 ATR | 303 | 32,3 (27–38) | +10,26 | −2,80 | **+1,425** | 1,75 | 0,012 |
| C2-S idem short | 268 | 31,3 | +5,22 | −2,50 | −0,078 | 0,95 | 0,60 |
BH q=0,05 (9 pruebas): el menor p (0,012) supera su umbral (0,0056). Holdout E19 no abierto por E19.

## E19b · confirmación secuencial de C2-L (parámetros congelados) · REFUTADA
1. Activos nuevos (DOT ATOM NEAR TRX UNI FIL ETC BCH XLM ALGO), 2021-03 → 2024-06: n 233, 34,3 % gan (28,5–40,6),
   gan. media +9,36 %, pérd. media −2,67 %, EV +1,461 %, PF 1,83, p 0,046 → PASA (α 0,05).
2. Holdout sellado (10 monedas originales, 2024-07-01 → 2026-12-08), abierto UNA vez 2026-12-09T01:08:34Z:
   n 368, 29,6 % gan (25,2–34,5), gan. media +7,98 %, pérd. media −2,63 %, EV +0,513 %, PF 1,28, p 0,20, DD de la
   curva (suma de % a tamaño fijo, 10 monedas) 205 % → NO PASA (p ≥ 0,05).
   Por año: 2024-S2 n84 EV −0,19 %; 2025 n114 +1,67 %; 2026 n170 +0,09 %. Costo 0,15 %: EV +0,61 %.

## Lectura
- Las reglas de análisis técnico de academia (cascada de temporalidades, checklist de 8 puntos) y la ruptura del scalper
  NO tienen borde bruto: EV bruto ≈ 0 (EV neto ≈ −costo) con miles de trades. Achicar la frecuencia no las salva.
- Lo único con EV positivo en las tres muestras es seguir la tendencia en 4H (pocos trades, gana 30 %, ganancia media
  3–4× la pérdida media), pero en el holdout el borde se achicó a +0,5 %/trade y no es distinguible del azar; 2026
  (régimen actual) ≈ 0. No se integra como estrategia operativa.
- Siguiente paso legítimo: sombra prospectiva de C2-L con los mismos parámetros (datos nuevos, sin capital).

## E20 · momentum transversal semanal (prereg `prereg-e20-momentum-transversal-20261209.md`, commit 98d7396) · REFUTADO en desarrollo
20 monedas, top 3 por retorno de L días, rebalanceo semanal, costo 0,125 %/lado sobre lo rotado. Desarrollo 2021-03 → 2024-06
(174 semanas). Benchmark canasta igual ponderada: +73 % compuesto.
| candidato | media semanal | % semanas + | Sharpe | máx DD | compuesto | exceso medio vs canasta | p |
|---|---|---|---|---|---|---|---|
| M7 | +0,56 % | 49,4 | 0,30 | 93,5 % | −40 % | −0,34 %/sem | 0,30 |
| M28 | +1,17 % | 49,4 | 0,62 | 73,5 % | +70 % | +0,27 %/sem | 0,11 |
| M7F (BTC > SMA200) | +0,46 % | 24,7 | 0,43 | 62,3 % | +37 % | −0,44 %/sem | 0,24 |
| M28F | +0,37 % | 24,7 | 0,38 | 57,4 % | +25 % | −0,53 %/sem | 0,28 |
Ninguno sobrevive BH (q 0,05, 4 pruebas) ni le gana a comprar y mantener la canasta. Holdout de E20 no abierto.

## Nota de horario
Las horas "~" escritas en los preregistros eran estimadas; la hora real es la del commit (E19 133c3f2, E19b 4867e7c,
E20 98d7396) y todos son anteriores a la corrida que evalúan (holdout E19 abierto 2026-12-09T01:08:34Z).

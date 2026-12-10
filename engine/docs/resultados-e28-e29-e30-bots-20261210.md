# Qué hacen los bots "rentables" y qué sobrevive con nuestros datos · E28, E29, E30 · 2026-12-10

Preregistro: `engine/docs/prereg-e28-e29-bots-funding-grilla-20261210.md` (copia de la carpeta del proyecto knowledge/claude/) (E28/E29 06:04 UTC, E30 06:11 UTC, antes de mirar datos).
Código: `research/e28/e28_e29_e30.js` (Chrome de Nelson, endpoints públicos de fapi.binance.com).
Complementa (no repite) `knowledge/claude/evidencia-literatura-bots-20261204.md`.

## 1. Qué hay detrás de cada familia de bots (evidencia verificada vs marketing)
| familia | quién paga la ganancia | evidencia real | veredicto |
|---|---|---|---|
| Cash-and-carry (largo spot + corto perp) | especuladores apalancados que pagan funding | Vine 2026 (30 perps Binance 2023-01→2026-05): +5,6 %/año neto, decreciente cada año y negativo en 2026; BTC 12/2025-02/2026 ≈ 4 %/año. BIS WP 1087: carry promedio > 10 %/año en 2018-22 con riesgo de crash. | Muerto para capital chico: rinde menos que una tasa libre de riesgo. |
| Funding transversal (largo funding bajo / corto funding alto) | mismo | Vine 2026: Sharpe OOS 0,39, DSR 0,63, PBO 0,81, DD −35 %. | **E28: refutado con nuestros datos** (abajo). |
| Grilla spot/futuros (Pionex, Bitget, 3Commas, Binance) | nadie en un paseo aleatorio: EV 0 antes de costos (arXiv 2506.11921) | Solo backtests en tramos alcistas, sin OOS; Bitsgap usa trayectorias inventadas. | **E29: refutada** (abajo). Gana muchos días y pierde plata. |
| Market making (Hummingbot) | el que cruza el spread, menos la selección adversa | arXiv 2502.18625: con 232.897 órdenes reales en Binance, las órdenes que más se llenan son las que peor rinden después; asumen el mejor tier (maker −0,5 bp). Hummingbot no publica rentabilidad de su comunidad (solo retención). | Inviable con fees VIP0; necesita rebates y latencia. |
| Estrategias Freqtrade populares (NostalgiaForInfinity) | — | Clonado el repo: `stoploss = -0.99` (sin stop real), recompras/"grind" (DCA), 69 k líneas, blacklist curada a mano tras cada colapso (sesgo retrospectivo), backtests solo en comentarios de commits. | Alto acierto por aguantar perdedoras; mismo patrón que E18/E24. Descartado. |
| Copy trading | seguidores | KuCoin cita un estudio de 100 k resultados: ~48 % de seguidores en ganancia; fuente con conflicto de interés. | No es evidencia de borde. |
| Vault HLP de Hyperliquid (on-chain, verificable) | liquidados forzados + spread | US$ 137 M acumulados desde 05/2023 sin PnL negativo; ~41 % en 2 eventos de cascada (10/10/2025, 31/01/2026). | La pista real: la plata está en dar liquidez en las cascadas. → E30. |
| Agentes LLM | — | (ya en evidencia-literatura) mediana −44 % en Alpha Arena. | Descartado como decisor de timing. |

## 2. E28 · factor transversal de funding · REFUTADO en desarrollo (2022-07 → 2024-06, 104 semanas, 30 perps)
Neto +0,037 %/semana, Sharpe 0,16, p 0,42 (bruto +0,082 %). El funding cobrado aporta +0,145 %/semana, pero la pata corta
(monedas con funding alto) pierde −0,44 %/semana: el funding alto marca tendencia que sigue, no reversión. 3d y 14d tampoco
(p 0,58 / 0,23). Holdout sin abrir. Coincide con Vine (2023: Sharpe −0,57; 2024: 0,45).

## 3. E29 · grilla neutral diaria en perps · REFUTADA (0/15 pasan BH; holdout sin abrir)
| activo | s 0,5 % neto pb/día (días +) | s 1 % | s 2 % |
|---|---|---|---|
| BTC | −18,1 (66 %) | −6,6 (59 %) | −1,3 (38 %) |
| ETH | −22,5 (66 %) | −10,3 (64 %) | −3,6 (48 %) |
| SOL | −46,7 (55 %) | −13,7 (67 %) | +2,0 (62 %) p 0,47 |
| XRP | −9,3 (66 %) | +1,7 (71 %) p 0,47 | +3,5 (58 %) p 0,41 |
| DOGE | −30,5 (63 %) | −0,4 (68 %) | +11,2 (60 %) p 0,058 |
Antes de costos la grilla fina también pierde en BTC/ETH/SOL (−7 a −21 pb/día): el precio intradía tiende a seguir, no a
revertir, a escala 0,5–1 %. La "trampa de acierto" medida: 55–71 % de días ganadores con media negativa y DD de 50–99 %.

## 4. E30 · atrapa-mechas (compra límite a d bajo el cierre de hace 1 h, salida a 4 h) · PASA desarrollo y holdout
Desarrollo (8 pruebas, BH q 0,05): pasan d5-H4-largo (n 412, 67 % gan., EV +0,89 %/trade, PF 1,87, p 0,0007) y d3-H4-largo
(n 1329, EV +0,36 %, PF 1,39, p 0,006). Cortos 0/4 (vender en el squeeze no funciona). Robustez en desarrollo: sin los 5
mejores días EV +0,61 %; 19/24 meses positivos; débil en 2022-S2 (+0,11 %) con mercado bajista.
Aclaraciones al preregistro (señaladas por el validador, no cambian el resultado):
- El código salta las velas que ABREN debajo del nivel (llenado a precio de apertura, no al nivel); el texto del preregistro
  solo dice "low < nivel". Incluirlas con llenado a la apertura da EV +0,90 % (d5) y +0,34 % (d3) en desarrollo: igual.
- El preregistro de E30 no fijó umbral de holdout; se aplicó el mismo de E29 (media > 0 y p ≤ 0,05). Con Bonferroni sobre
  las 2 pruebas (0,025) también pasa.
- El hash del encabezado (f2e67977…) se calculó sobre la sección E28/E29 antes de agregar E30 y de corregir la hora del
  encabezado, por eso no coincide con el archivo actual. La prueba de anterioridad es la copia en la carpeta del proyecto
  (knowledge/claude/), no git.
Holdout 2024-07 → 2026-12 (abierto una vez): **d5-H4-L n 342, 62 % gan., gan. media +2,82 % / pérd. −2,93 %, EV +0,65 %/trade,
PF 1,59, p 0,022 → pasa** (también con Bonferroni 0,025). d3-H4-L EV +0,21 %, p 0,063 → no pasa.
Advertencia: el borde decae: por semestre +1,11 / +0,76 / +0,14 / +0,62 / −0,36 % (2026-S2, n 33). Frecuencia ~0,4 trades/día
en 5 monedas. Costos 0,09 % ida y vuelta; con los perps del simulador (0,095 % con funding) el resultado no cambia.

## 5. Decisión
- E30 d5-H4-L entra al sandbox virtual como libro `wick5m_cascada` (USD 100 virtuales, 20 % por trade, máx. 5): migración 025.
  NO entra al portafolio operativo: el borde 2026-S2 es negativo y la muestra reciente chica. Revisión a 30 días / 30 trades.
- Limitación del sandbox: usa velas spot (ccxt spot) mientras el backtest usó perps; solo mira la última vela cerrada (si el
  motor está caído se pierden llenados).
- Próximo: E30b preregistrado con más monedas (20 perps) para subir frecuencia, y filtro de régimen solo con holdout nuevo.

# Resultados E30b · atrapa-mechas en 15 monedas nuevas · 2026-12-10

Preregistro: `engine/docs/prereg-e30b-atrapa-mechas-15-monedas-20261210.md` (11:05 UTC, antes de bajar datos). Regla de E30
d5-H4-largo sin cambios; costo 0,095 %. Datos: perps 5m de fapi.binance.com, 2022-07-04 → 2026-12-07, 465.996 velas por
moneda, sin huecos. Código: igual a `research/e28/e28_e29_e30.js` (E30.sim) con costo 0,00095.

## Principal (1 prueba) · PASA
n 2452 trades en 456 días distintos, 59,4 % ganadoras, gan. media +2,75 % / pérd. media −3,12 %, **EV +0,365 %/trade,
PF 1,29, p 0,035** (bootstrap por día, 5000).
12 de 15 monedas con EV > 0 (BNB +1,21, XLM +0,94, LTC +0,74, BCH +0,53, ETC +0,52, AVAX +0,43, NEAR +0,42, AAVE +0,40,
FIL +0,31, UNI +0,19, LINK +0,17, TRX +0,16, DOT +0,04; ADA −0,08, ATOM −0,11).
Informativo d3-H4: n 9537, EV +0,189 %, PF 1,18, p 0,013.

## Por semestre (d5) · el borde depende del régimen
2022-S2 −0,20 · 2023-S1 +0,57 · 2023-S2 +1,48 · 2024-S1 +0,77 · 2024-S2 +0,53 · 2025-S1 −0,05 · 2025-S2 −0,52 ·
2026-S1 +0,45 · 2026-S2 +0,07 (%/trade). Pierde en tramos bajistas (2022-S2, 2025-S2), igual que E30 y que E18/E24:
comprar caídas funciona cuando el mercado de fondo sube.

## Decisión
- Como estaba preregistrado, el libro `wick5m_cascada` del sandbox pasa a 20 monedas (migración 026); tamaño 10 % y
  máx. 10 abiertas para no recortar cascadas simultáneas. Frecuencia esperada ≈ 2 trades/día.
- No entra al portafolio: EV reciente cercano a 0 y dependencia de régimen. Un filtro de régimen (p. ej. SMA200 diaria)
  es la próxima hipótesis (E30c), y se evalúa solo con datos prospectivos del sandbox o con un holdout nuevo.

# Resultados E32 · vender subidas bruscas en régimen bajista · 2026-12-10

Preregistro: knowledge/claude/prereg-e32-cortos-subida-regimen-bajista-20261210.md (21:44 UTC, sha256 d546dfc3…, antes
de bajar datos). Código: research/e32/e32.js (Chrome de Nelson, data.binance.vision). Datos: perps 5m de 20 monedas,
2022-06-01 → 2026-12-09, sin huecos. Régimen por moneda: diario completo anterior vs SMA200. Costo 0,095 %.

## Primarias (desarrollo 2023-01 → 2025-06) · REFUTADAS 4/4, holdout NO abierto
| prueba | n | acierto | gan./pérd. media | EV %/trade | PF | p | exceso s/deriva | monedas + |
|---|---|---|---|---|---|---|---|---|
| S-d3-H1 | 2937 | 50,2 % | +1,20 / −1,65 | −0,220 | 0,73 | 0,996 | +0,02 | 2/20 |
| S-d3-H4 | 2397 | 46,0 % | +1,78 / −2,40 | −0,476 | 0,63 | 0,999 | +0,12 | 1/20 |
| S-d5-H1 | 645 | 51,5 % | +1,65 / −2,48 | −0,352 | 0,71 | 0,932 | −0,03 | 4/20 |
| S-d5-H4 | 561 | 46,2 % | +2,14 / −3,50 | −0,897 | 0,52 | 0,998 | +0,10 | 2/20 |
Negativas en ambas mitades. Una subida brusca de 3–5 % en una hora sigue subiendo aun con el diario bajo la SMA200:
vender el pico pierde. Junto con E30 (cortos sin filtro 0/4), el "fade" de subidas queda descartado en 1h–4h.

## Informativas (largos, holdout contaminado: no se abrió)
| prueba (desarrollo) | n | acierto | EV % | PF | p | exceso | monedas + |
|---|---|---|---|---|---|---|---|
| L-d3-H4 régimen alcista | 4804 | 59,8 % | +0,384 | 1,37 | 0,003 | +0,66 | 20/20 |
| L-d5-H4 régimen alcista | 1360 | 63,3 % | +0,709 | 1,60 | 0,007 | +1,19 | 18/20 |
| L-d3-H4 régimen bajista | 2642 | 61,9 % | +0,357 | 1,37 | 0,012 | +0,61 | 18/20 |
| L-d5-H4 régimen bajista | 682 | 66,4 % | +0,690 | 1,63 | 0,027 | +1,08 | 17/20 |
Comprar la caída funcionó en desarrollo con régimen alcista Y bajista por moneda: el filtro SMA200 no agrega nada en
2023-01→2025-06. La caída del borde en 2025-S2 (E30b) no se explica por el régimen de la moneda. No se cambia la regla
de los libros wick (no hay evidencia para filtrar).

## Decisión
- E32 refutado; nada nuevo al sandbox. El lado corto sigue sin regla con borde (E27, E27b, E30, E31, E32).
- Los libros atrapa-mechas siguen igual (d5 y d3) y se miden prospectivamente.

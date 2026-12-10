# E27 · resultados de desarrollo (2026-12-10, ~05:40 UTC)

Preregistro: prereg-e27-alta-frecuencia-bidireccional-20261210.md (4a85aa4, enmiendas b2a4926 y 919be2e, antes de
descargar datos). Script: research/e27/e27.js (36a39c7 + caché 2d4d7b7). 20 monedas, velas 5m spot 2022-05 → 2024-12,
entradas 2023-01-01 → 2024-12-31 (731 días). Holdout 2025–2026 NO abierto en esta corrida.

## Veredicto: REFUTADO según el criterio preregistrado
- 0 de 290 pruebas pasan BH (q = 0,05). Ninguna cumple los criterios 1–5. Enrutador walk-forward: RT-A EV +0,003 %,
  PF 1,00, p 0,49; RT-B EV +0,13 %, PF 1,07, p 0,25.
- 5m (144 pruebas, 10–70 operaciones/día): 0 con EV neto positivo. Mejor: −0,069 %/op.

## La trampa del acierto alto, medida
A-5m-R1-P3-a1-b3 cumple lo que pidió Nelson en cantidad: 21 operaciones/día, 72 % ganadoras (15 de 21). Pero gana en
promedio 0,27 % y pierde 0,94 %: necesita 77,8 % de acierto para empatar. EV −0,069 %/op, PF 0,74, negativo en 2023 y
2024 y en las 12 monedas. Con USD 100 al 10 % por operación: ≈ −0,15 USD/día.

## Lo único que apunta a algo: régimen top-down + retroceso profundo en 1h
- Familia 1h con filtro de régimen (R1): 26 de 72 con EV > 0. La misma familia SIN filtro (R0): 0 de 72. El filtro
  diario+4h es lo que separa; los gatillos solos pierden.
- A-1h-R1-P2-a2-b3: n 882, 1,2/día, acierto 60 %, +2,19 % / −2,74 %, EV +0,23 %, PF 1,21, p 0,052, + en 2023 y 2024.
- B-1h-R1-P2-a2-b3: n 435, 0,6/día, acierto 63 %, EV +0,50 %, PF 1,33, p 0,021, + en ambos años, 6/8 monedas.
- El borde está en los LARGOS en tendencia alcista (EV +0,34 % / +1,27 %); los cortos en tendencia bajista ≈ 0 (+0,04 a
  +0,07 %). Cortos sin filtro de régimen: −0,20 %/op.
- No pasa BH con 290 pruebas: es evidencia preliminar, no validada.

## Próximos pasos
1. E27b: prueba confirmatoria única en el holdout 2025–2026 (preregistro aparte, antes de bajar esos datos).
2. Sandbox de perps (capital virtual, PR aparte): candidata 1h-R1-P2 en 20 monedas + control 5m de acierto alto
   para medir prospectivamente que acertar 72 % pierde plata.

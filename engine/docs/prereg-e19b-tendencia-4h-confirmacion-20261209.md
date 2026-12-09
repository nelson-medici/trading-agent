# Preregistro E19b · Confirmación de C2-L (tendencia 4H, Donchian 20 + EMA200, trailing 3·ATR)

Escrito 2026-12-09 ~02:05 UTC, después de ver SOLO el desarrollo de E19 y ANTES de descargar los activos nuevos o
abrir el holdout. Parámetros de C2-L congelados tal como en `prereg-e19-menos-trades-mas-grandes-20261209.md`.

## Resultado de E19 en desarrollo (2021-03 → 2024-06, 10 monedas, costo 0,25 %)
Ningún candidato sobrevive BH q=0,05 sobre 9 pruebas → por el preregistro E19, la familia queda refutada en esa forma y
el holdout NO se abrió en E19. Detalle (n, % gan., gan. media, pérd. media, EV neto, PF, p bootstrap por día):
- A-L2 3320 · 34,1 % · +2,47 % · −1,61 % · −0,216 % · 0,80 · 1,00
- A-L3 3042 · 26,8 % · +3,70 · −1,61 · −0,183 · 0,84 · 0,998
- A-S2 3188 · 35,9 % · +2,32 · −1,59 · −0,189 · 0,81 · 0,999
- A-S3 2982 · 28,4 % · +3,51 · −1,59 · −0,143 · 0,87 · 0,966
- B8 9 · 44,4 % · −0,99 · 0,54 · 0,79 (n insuficiente) · B6 177 · 37,9 % · −0,406 · 0,75 · 0,92
- C1 (momentum del scalper en 15m) 11550 · 35,8 % · −0,244 · 0,81 · 1,00
- **C2-L 303 · 32,3 % · +10,26 % · −2,80 % · EV +1,425 % · PF 1,75 · p 0,012** (umbral BH del primero: 0,0056 → no pasa)
- C2-S 268 · 31,3 % · −0,078 · 0,95 · 0,60
Informativo C2-L: positivo en 7/10 monedas, por año 2021 +0,91 %, 2022 +0,00 %, 2023 +2,00 %, 2024 +1,22 %; costo 0,15 % → EV +1,53 %.

## Hipótesis
C2-L tiene EV neto > 0 fuera de las monedas y del período en que se observó.

## Pruebas (ambas deben pasar; α = 0,05 cada una, prueba secuencial: la 2 solo se abre si pasa la 1)
1. **Activos nuevos, mismo período de desarrollo:** DOT, ATOM, NEAR, TRX, UNI, FIL, ETC, BCH, XLM, ALGO (USDT, 1h → 4h),
   entradas 2021-03-01 → 2024-06-30. Pasa si n ≥ 30, EV neto > 0, PF > 1,1 y p bootstrap por día < 0,05.
2. **Holdout sellado de E19:** las 10 monedas originales, entradas 2024-07-01 → 2026-12-08 (`E19.unseal(['C2-L'])`, una
   sola vez). Pasa si n ≥ 20, EV neto > 0, PF > 1,1 y p < 0,05.
Costo 0,25 % ida+vuelta en ambas.

## Decisión
- Pasan ambas → C2-L se integra al motor como estrategia en papel (simulado), por la compuerta, con su validación
  prospectiva. No reemplaza al scalper 1m; es la vertical "menos trades, más grandes".
- Falla cualquiera → refutada; no se reabre con otros parámetros en estos datos.

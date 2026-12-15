# E33 · Resultados (2026-12-15) · prerregistro: prereg-e33-cambio-de-enfoque-20261215.md
Datos: data.binance.vision vía s3-ap-northeast-1.amazonaws.com (la nube SÍ llega; descubierto hoy). 24 monedas fijas ex-ante, spot+perps 1d+funding, 2019-08→2026-12-13.
Código: research/e33/ (dl.py, bt.py, now.py). Simulación con USD 100, orden mín. USD 5, costos 0,12-0,15 % por lado spot, 0,07-0,10 % perps + funding real.
Desarrollo 2020-01→2023-06; holdout 2023-07→2026-12-14 abierto UNA vez solo para los 3 que pasaron (log research/e33/holdout_access.log).

## Desarrollo (BH q 0,10 sobre 10 p; regla DD < 40 %)
| Estrategia | CAGR | Sharpe | DD | n op | acierto | EV USD/op | PF | p | ¿pasa? |
|---|---|---|---|---|---|---|---|---|---|
| B0 BTC buy&hold | 51 % | 0,95 | −77 % | 1 | | | | | baseline |
| S1a TSMOM largo 24 monedas | 30 % | 0,90 | −51 % | 344 | 36 % | +0,44 | 1,38 | 0,041 | no (DD) |
| S1b TSMOM BTC+ETH | 38 % | 1,09 | −49 % | 24 | 42 % | +8,76 | 2,19 | 0,035 | no (DD) |
| S2 TSMOM largo/corto perps | 12 % | 0,55 | −46 % | 520 | 39 % | +0,09 | 1,13 | 0,147 | no (BH, DD) |
| S3a momentum altcoins con filtro BTC | 268 % | 1,88 | −50 % | 191 | 55 % | +49 | 1,79 | 0,004 | no (DD) |
| S3b momentum neutral L/S perps | 41 % | 1,16 | −33 % | 698 | 48 % | +0,34 | 1,20 | 0,015 | SÍ |
| S4 carry spot-perp neutral | 10,7 % | 8,35 | −0,6 % | 56 | 70 % | +0,76 | 53,9 | <0,001 | SÍ |
| S5a BTC > SMA50 | 79 % | 1,49 | −57 % | 30 | 30 % | +22 | 1,96 | 0,008 | no (DD) |
| S5b BTC > SMA100 | 61 % | 1,26 | −38 % | 24 | 33 % | +17,9 | 2,64 | 0,020 | SÍ |
| S5c BTC > SMA200 | 38 % | 0,93 | −63 % | 13 | 15 % | +16,3 | 2,45 | 0,067 | no (DD) |
| S5d rotación BTC/ETH/efectivo | 85 % | 1,30 | −63 % | 27 | 56 % | +28 | 1,86 | 0,007 | no (DD) |
B0 canasta equiponderada: no ejecutable con USD 100 (24 × 4,2 USD < mínimo 5).

## Holdout 2023-07→2026-12 (evaluación única)
| Estrategia | CAGR | Sharpe | DD | n op | acierto | EV USD/op | PF | media/día (IC95) | p | veredicto |
|---|---|---|---|---|---|---|---|---|---|---|
| B0 BTC buy&hold | 13,6 % | 0,51 | −65 % | 1 | | | | +6,5 pb | | baseline |
| S5b BTC > SMA100 | 26,0 % | 0,92 | −35 % | 23 | 17 % | +5,33 | 2,25 | +8,2 pb (−1,1; 18,6) | 0,057 | VALIDADA |
| S4 carry | 2,2 % | 6,13 | −0,4 % | 38 | 68 % | +0,20 | 16,0 | +0,75 pb (0,4; 1,1) | <0,001 | VALIDADA (rinde poco) |
| S3b momentum neutral | −9,9 % | −0,09 | −43 % | 729 | 43 % | −0,04 | 0,93 | −0,7 pb (−9,9; 9,2) | 0,54 | REFUTADA |

## Lectura
- S5b es la primera estrategia del proyecto con EV neto > 0 y PF > 1 en desarrollo Y holdout. Acierto bajo (17-33 %) con ganancias grandes: perfil de tendencia. Salió de BTC el 2026-11-05 a 76.088; BTC al 13/12: 47.601 (−37 %). Hoy: efectivo (BTC muy debajo de SMA100 73.133).
- S4 es casi libre de riesgo direccional pero el funding se comprimió en 2023-26 (2,2 %/año con margen 1x conservador); hoy funding sin datos de diciembre (mensual). Útil como uso de capital ocioso, no como motor de ganancia.
- La familia de cortos sigue sin borde (S2 y S3b fallan): confirma E27-E32.
- Límites: universo de 24 monedas grandes de 2019 (ex-ante); delistings salen al último cierre (optimista); mínimo por símbolo de perps (BTC 100 USD) no modelado en S3b/S4; p de S5b 0,057 es evidencia moderada (n 23 operaciones).
- Pendiente: S6 equities (falta fuente de datos accesible desde la nube; Yahoo bloqueado).

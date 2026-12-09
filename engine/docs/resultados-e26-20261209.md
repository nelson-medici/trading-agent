# E26 · resultados · Core acumulación escalonada en piso (BTC/ETH) · 2026-12-09 ~20:00 UTC
Preregistro: `prereg-e26-core-acumulacion-piso-20261209.md` (escrito antes). Código: JS en el Chrome de Nelson sobre
data-api.binance.vision, velas 1w 2017-08 → 2026-12 (487 semanas). Costo 0,20 %. Tramos semanales, autocorrelados.

| activo | regla | tramos (n con 52 s) | 26 s media / % pos / peor | 52 s media / mediana / % pos / peor | 104 s media / % pos |
|---|---|---|---|---|---|
| BTC | A (DD≥50 % y < EMA200 sem.) | 72 (67) | +58 % / 90 % / −36 % | +86 % / +95 % / 99 % / −3 % | +112 % / 100 % |
| BTC | B1 (solo DD≥50 %) | 195 (190) | +37 % / 66 % / −57 % | +78 % / +72 % / 89 % / −61 % | +102 % / 100 % |
| BTC | B0 (DCA siempre) | 486 (434) | +16 % / 60 % / −60 % | +34 % / +19 % / 73 % / −75 % | +69 % / 82 % |
| ETH | A | 186 (147) | +37 % / 73 % / −61 % | +60 % / +65 % / 80 % / −42 % | +112 % / 100 % |
| ETH | B1 | 290 (250) | +38 % / 71 % / −83 % | +66 % / +73 % / 79 % / −77 % | +113 % / 92 % |
| ETH | B0 | 486 (434) | +25 % / 65 % / −83 % | +44 % / +30 % / 74 % / −91 % | +79 % / 86 % |
Tramos A por año: BTC 2018 8 · 2019 16 · 2020 3 · 2022 30 · 2023 10 · 2026 5. ETH 2018 23 · 2019 52 · 2020 28 · 2022 26 · 2023 8 · 2025 10 · 2026 39.

Criterio preregistrado: A > B0 a 52 s en BTC y ETH y ≥ 70 % positivos → **APOYA**, clasificación **PRELIMINAR**
(≈3 ciclos; BTC/ETH son sobrevivientes; sin holdout). La condición EMA200 mejora el peor caso frente a B1.
Advertencia viva: el ciclo actual ya está en curso. Tramos A desde 2025-09: BTC 5 (costo medio 57,3k, hoy −13 %);
ETH 39 (costo medio 1.985, hoy −25 %). Hoy: BTC DD −63 %, ETH DD −71 %, ambos bajo EMA200 semanal → la regla compra.
Decisión: propuesta a Nelson (tarjeta 09/12) para operar en Core como `core_accum`, medida aparte.

## Notas de implementación (motor, 09/12; no cambian el preregistro)
- ATH: el motor y el backtest usan el máximo de semanas cerradas incluida la última (el preregistro dice "máximo
  previo"; a cierre semanal la diferencia es nula, porque el cierre ≤ el máximo de su semana).
- El motor ejecuta al precio del ticker cuando corre el job (minuto 12 de cada hora), no al cierre semanal; semanas
  con el motor apagado no se recuperan. Script reproducible: research/e26/e26.js.

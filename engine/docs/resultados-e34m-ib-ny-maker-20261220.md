# E34M · IB de NY con entrada maker en el retesteo · resultados de desarrollo (2026-12-20)

Preregistro: `engine/docs/prereg-e34m-ib-ny-maker-20261220.md` (commit 8283918, antes del código). Código y salidas:
`/mnt/project-files/research/e34m/` (e34m.py, summary_dev.csv, trades_dev.csv, adverse_dev.csv). Datos: perps USDT-M 5m
BTC/ETH/SOL/BNB/XRP de data.binance.vision (S3). Desarrollo 2020-01-01 → 2023-06-30, una corrida. Costo 0,10 %.

## Resultado: REFUTADO en desarrollo. Holdout NO abierto (sin holdout_access.log).
| Ensayo | n | cobertura | llenado | acierto | EV bruto | EV neto | IC95 neto | PF | p | monedas + | EV neto a 0,15 % |
|---|---|---|---|---|---|---|---|---|---|---|---|
| E34M | 1865 | 40,9 % | 88,6 % | 31,5 % | +0,070 % | **−0,030 %** | [−0,108, +0,050] | 0,95 | 0,77 | 2/5 | −0,080 % |
| E34M-TD | 809 | 17,7 % | 88,7 % | 32,5 % | +0,055 % | −0,045 % | [−0,152, +0,069] | 0,92 | 0,79 | 2/5 | −0,095 % |
Criterio (n ≥ 150, EV > 0, PF > 1,10, p < 0,0042, ≥ 3/5): ninguno pasa. Baselines: no operar 0; E34 H2 taker −0,011 %.
Por moneda (E34M): BTC +0,105, ETH +0,060, BNB −0,023, SOL −0,171, XRP −0,149. Por año: 2020 −0,17, 2021 −0,10, 2022 +0,16, 2023 +0,03.

## Selección adversa (la causa)
Entrada taker al cierre de la vela de ruptura (mismo stop y salida, costo 0,15 %), separada por lo que hizo el límite:
- rupturas donde el límite se llenó (1865, 89 %): EV bruto −0,17 %, 27 % positivas;
- rupturas donde no se llenó (241, 11 %): EV bruto +2,30 %, 90 % positivas (no operable: "no volvió al borde" se sabe
  después; por construcción son las rupturas que siguieron de largo);
- todas: +0,11 % bruto (coherente con +0,14 % de E34 H2).
La mejora de precio del maker (~+0,24 % en las llenadas) no compensa que el límite se llena casi solo en las rupturas que fallan.

## Validación
Validador independiente (opus, solo lectura): APPROVE. Reimplementación propia reproduce 2674/2674 operaciones, 0 diferencias;
hash del preregistro verificado; sin acceso al holdout; régimen TD sin look-ahead. Hallazgos todos de severidad baja
(semilla del bootstrap compartida, cobertura sobre 5 monedas aunque SOL empieza 09/2020, gap en la vela del llenado
cobrado de forma pesimista, como fija la regla).

## Conclusión y regla
- La dirección del IB de NY existe (E34 H2-dir 53,4 %), pero todo su valor está en las rupturas que no retestean. Entrar en
  el borde, a mercado (E34 H2) o con límite (E34M), no paga costos. Familia "IB NY entrada en el borde" cerrada.
- Regla general: un límite pasivo en una ruptura sufre selección adversa; toda hipótesis maker debe reportar la tabla
  llenadas vs no llenadas antes de atribuir borde al ahorro de comisión.

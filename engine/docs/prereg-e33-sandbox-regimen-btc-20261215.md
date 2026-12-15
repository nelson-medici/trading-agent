# E33-SB · Libro sandbox regimen_btc_sma100 (prerregistro prospectivo, 2026-12-15)
Origen: E33 S5b validado en desarrollo (2020-01→2023-06) y holdout sellado (2023-07→2026-12-14): CAGR 26 % vs 13,6 % BTC
buy&hold, DD −35 % vs −65 %, n 23, EV +5,33 USD/op, PF 2,25, p 0,057 (resultados-e33-cambio-de-enfoque-20261215.md).

Regla (engine/src/sandbox/book.py, trig "SMA"): al cierre diario UTC de BTC/USDT spot, si cierre > SMA100 → largo con 100 %
del capital de trading del libro (USD 100 virtual); sale al primer cierre que no supera la SMA100. Costos 0,12 % por lado.
40 % de cada ganancia al balde savings del libro. Paridad con research/e33/bt.py: test_regime_parity_with_backtest_rule_day_by_day.
Al 2026-12-13 BTC 47.601 < SMA100 73.133: el libro arranca en efectivo (decisión NO TRADE, también registrada como resultado).

Evaluación prospectiva (sin tocar la regla): revisión mensual; decisión a los 6 meses (2027-06-15) o con 4 operaciones cerradas,
lo que llegue después. Aceptación para proponerla como regla de Core vía compuerta: retorno del libro ≥ BTC buy&hold del mismo
período O DD máx ≤ 60 % del DD de buy&hold, y EV neto ≥ 0. Rechazo: DD del libro > DD de buy&hold, o 3 operaciones seguidas
con pérdida mayor a 10 % cada una. Muestra chica por diseño (estrategia de baja frecuencia): el resultado prospectivo es
complementario a la validación histórica, no la reemplaza.

Nota de ejecución (validador): tras un reinicio del motor o más de 3 días caído sin posición, el libro entra al cierre actual
si el régimen está activo, no donde habría entrado el backtest. Diferencia de precio de entrada aceptada y reportada en la evaluación.

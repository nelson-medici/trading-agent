# Preregistro E30c · atrapa-mechas d3 en el sandbox (prospectivo) · 2026-12-10 17:00 UTC

Escrito antes de que el libro registre su primera operación. No se modifica después de ver resultados.

## Motivo
El 2026-12-10 el sandbox hizo 4 operaciones en 6 h; `wick5m_cascada` (d = 5 %) no tuvo ninguna porque ninguna de sus
20 monedas cayó 5 % en una hora en 3 días. Nelson pide operación diaria. La variante d = 3 % de la misma regla es la
única con frecuencia diaria y algo de evidencia fuera de muestra:
- E30 desarrollo (5 monedas, 2022-07→2024-06): n 1329, EV +0,36 %, PF 1,39, p 0,006 (pasa BH).
- E30 holdout (2024-07→2026-12): EV +0,21 %, p 0,063 → NO pasa.
- E30b informativo (15 monedas nuevas, 2022-07→2026-12): n 9537 (~6/día), EV +0,189 %, PF 1,18, p 0,013.
Estado: evidencia preliminar. Por eso va solo al sandbox (capital virtual), nunca al portafolio.

## Regla (sin cambios respecto de E30 salvo d)
Libro `wick5m_d3`: compra límite a 3 % bajo el cierre de 12 velas 5m antes; llenado si la vela abre en o sobre el nivel
y su mínimo lo atraviesa; sin TP ni SL; sale a mercado a las 48 velas (4 h). Solo largos. Mismas 20 monedas que
`wick5m_cascada`. Capital virtual USD 100, 10 % por trade (compuesto), máx. 10 abiertas, sin límites diarios (100 %).
Costos del simulador: maker 0,02 % + taker 0,05 % + slippage 0,02 % + funding 0,005 % = 0,095 % ida y vuelta.

## Predicción, acierto y métricas
Predicción: cada entrada es una predicción de que el precio de salida (4 h) supera la entrada neto de costos.
Acierto = net_ret > 0. Se reportan n, acierto, EV neto %/trade, PF, P&L virtual, drawdown y exceso sobre la deriva.

## Evaluación (una sola vez)
Fecha: cuando se cumplan 30 días desde la primera operación o n ≥ 150, lo que ocurra último (máximo 60 días).
Aceptación (todas): EV neto medio > 0; PF > 1; bootstrap por día (5000) p ≤ 0,05 para EV > 0; y EV mayor que el de
un largo aleatorio de 4 h en la misma moneda y día (baseline de deriva). Si falla cualquiera: refutado en prospectivo.
Comparación secundaria: contra `wick5m_cascada` en el mismo período (no altera la aceptación).
Promoción al portafolio: no se decide con este preregistro; requeriría además filtro de régimen validado (E30c-régimen).

## Riesgos conocidos
Comprar caídas pierde en tramos bajistas (2022-S2, 2025-S2). Hoy el régimen de BTC es bajista, así que el primer mes
puede salir negativo: eso es parte de lo que se mide y no habilita cambiar la regla a mitad de camino.

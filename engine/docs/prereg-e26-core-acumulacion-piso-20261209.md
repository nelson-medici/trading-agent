# E26 · Core: acumulación escalonada en piso de ciclo (BTC/ETH) · preregistro · 2026-12-09 ~19:40 UTC

Escrito ANTES de correr. Origen: tesis de Nelson (comprar pisos tras caídas grandes) + E24-L descriptivo.
Contexto hoy (09/12, Binance 1d/1w): BTC 47.3k, DD −60 % del ATH 126,2k, bajo EMA200 semanal (69,1k);
ETH 1.429, DD −70 %, bajo EMA200 semanal (2.425). Todo el universo bounce bajo SMA200 diaria salvo NEAR.

## Regla A (fija)
- Semanal, al cierre de la vela 1w (Binance spot). Activos: BTCUSDT, ETHUSDT.
- Compra 1 tramo de igual nocional si: DD desde el ATH (máximo previo) ≥ 50 % Y cierre semanal < EMA200 semanal.
- Sin stop. Salida: todos los tramos abiertos del activo cuando el cierre semanal ≥ 2 × costo medio, o cuando
  el DD vuelve a ≤ 20 %, lo primero. Costo 0,20 % ida y vuelta.
- Métrica primaria: retorno neto por tramo a 52 semanas (marcado a mercado o salida si antes).
  Secundarias: a 26 y 104 semanas, % tramos positivos, peor tramo, MAE del portafolio de tramos, semanas hasta salir.
## Base
- B0: DCA semanal incondicional (un tramo todas las semanas) en el mismo activo, mismas métricas.
- B1: regla A sin la condición EMA200 (solo DD ≥ 50 %).
## Criterio (descriptivo; NO es validación)
Hay 2–3 ciclos: ninguna prueba tiene poder. Se clasifica PRELIMINAR. "Apoya" si A a 52 sem tiene media > B0 en
BTC y en ETH y ≥ 70 % de tramos positivos; "no apoya" si no. Los tramos semanales están autocorrelacionados: se
informa también por ciclo (episodio de DD ≥ 50 %). Holdout: ninguno (la validación decisoria es prospectiva).
## Decisión operativa propuesta (si apoya)
Core opera la regla A en vivo con tamaño acotado (ver doc de resultados), medida aparte (estrategia `core_accum`).

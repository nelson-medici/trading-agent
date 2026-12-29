# Evaluador de predicciones · cola v1.1 (2026-12-28)

**Problema.** `evaluate_predictions` leía las 200 pendientes más viejas, vencidas o no. Los pronósticos de
30/90/365 días quedan pendientes y suman 6 por día (2 símbolos × 3 horizontes). El 2026-12-29 01:40 UTC había 146
pendientes de ventana ≥ 21 días. Al llegar a 200, ninguna predicción más nueva se habría evaluado.

**Cambio.** Se listan las pendientes con columnas livianas (ventana corta primero, tope 1000) y se leen completas solo
las vencidas (hasta 200 por corrida, la que venció antes primero).

**Medición.** La calificación (`_evaluate_one`, `judge_terminal`, umbrales, velas) no se toca. Mientras las pendientes
no superaban 200, el conjunto evaluado es el mismo en ambas versiones, así que los acumulados siguen siendo comparables.
El ruido conocido del precio de vencimiento (EVAL-V2) no se corrige acá.

**Límite conocido.** Si algún día hay más de 1000 pendientes, quedan afuera las de ventana más larga y se registra
`prediction_eval_scan_full`.

**Pronóstico de horizonte.** Se intenta cada hora (antes, una hora fija) y registra una vez por día UTC. La hora real del
pronóstico es `predicted_at`. Desde este cambio puede haber dos registros separados por menos de 24 h.

**Rollback.** Revertir el commit.

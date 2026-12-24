# Niveles de las predicciones del scoring v2: sin redondeo (2026-12-23)

## Problema
`compute_stop_target` (src/risk/stops.py) redondeaba stop y objetivo a 2 decimales. En monedas de menos de 1 USD el nivel
quedaba en 0 (se guardaba nulo: PEPE) o del lado equivocado del precio (DOGE a 0,04906 con stop 0,05). El evaluador califica
primero por nivel tocado, así que esas predicciones salían `wrong` (stop imposible) o `correct` (objetivo imposible) sin
mirar el precio. Caso real: DOGE 2026-12-23 18:15 UTC, +1,45 % en 4 h, calificada `wrong`.

## Alcance medido (tabla predictions, source='scoring', 2026-12-24 ~01:40 UTC)
| Grupo (evaluadas = correct + wrong + partial) | n | correctas | acierto [Wilson 95 %] | acierto solo por dirección ±0,5 % |
|---|---|---|---|---|
| Todas (v1) | 2692 | 807 | 30,0 % [28,3–31,7] | 30,2 % |
| Sin niveles imposibles | 2548 | 767 | 30,1 % [28,4–31,9] | 30,3 % |
| Precio >= 1 USD | 1422 | 425 | 29,9 % [27,6–32,3] | 30,1 % |
| Precio < 1 USD | 1270 | 382 | 30,1 % [27,6–32,7] | 30,4 % |
| Niveles imposibles | 144 | 40 | 27,8 % [21,1–35,6] | 28,5 % |

"Sin niveles imposibles" incluye 84 filas con nivel nulo (PEPE), que se califican por dirección. El redondeo también deformó
niveles que quedaron del lado correcto en precios < 1 USD; la columna por dirección no depende de los niveles.

Los errores se compensan en el agregado (27 subas calificadas `wrong`, 26 no-subas calificadas `correct`), pero distorsionan
los cortes por símbolo (SEI, DOGE, TRX, OP). El bug no explica el bajo acierto del scoring.

## Cambio
- `compute_stop_target` devuelve los niveles sin redondear.
- `compute_rr_ratio` redondea el ratio a 6 decimales: con objetivo = 2 × stop (default 4/2 ATR; core 6/3 y equities 3/1,5 en config) el ratio es 2 y el umbral es `>= 2`; sin esto
  dependería del error de coma flotante. Tactical usa 5/4 (1,25) y no pasa ese chequeo ni antes ni ahora. Efecto colateral: `confidence_checks.rr_ok` deja de fallar al azar por redondeo.
  Ese chequeo solo se guarda y se muestra (`passes_high_confidence`); no decide estado, tamaño ni entrada.
- Cada predicción nueva del scoring lleva `context.levels_version = 2`. Sin marca = v1.
- No cambian el evaluador, los umbrales, las decisiones (ya calculaban sus niveles sin redondear) ni las filas viejas.

## Re-baseline
Las filas v1 no se reescriben (registros inmutables). El baseline v1 es la tabla de arriba. Desde el reinicio del motor se
mide v2 por separado con `context->>'levels_version' = '2'`; no se atribuye a mejora del modelo ninguna diferencia v1 → v2.
Las evaluaciones preregistradas que usen filas v1 (SC-1a) mantienen su definición primaria y agregan como sensibilidad el
resultado sin niveles imposibles y el corte por versión (v1 / v2). Fijado el 2026-12-23, antes de evaluar SC-1a.
`v_hit_rate_kpi`, `learning/analyzer.py` y `market_intelligence.py` no separan versiones: el corte se hace por consulta.

## Pendiente conocido
- `_score_pool` no pasa `side`: una predicción `bearish` recibiría niveles de largo. Hoy no ocurre (todas son `bullish`).
- Falta un test del cableado de `levels_version` en `_score_pool`.

## Rollback
Revertir el commit. Entra al próximo reinicio del motor.

# E24 · Resultados: ¿la lectura chartista de Analizar anticipa el movimiento?

- Preregistro: `engine/docs/prereg-e24-lectura-chartista-20261209.md` (v2, 16 pruebas, código fijado por sha256).
- Programa: `research/e24/e24.ts`, bundle `research/e24/e24.bundle.js` (sha256 `d3b36d7de3642a1b50af77b9eeeb57a4078b3528e1de92d8e56f968196b9d106`, verificado antes de ejecutar).
- Ejecución: 2026-12-09 18:02:54 UTC, en el navegador de Nelson contra data-api.binance.vision (la nube no llega a Binance).
- Período: desarrollo, 2021-03-01 a 2024-06-30. **Holdout (2024-07-01 a 2026-12-08): 0 accesos, sigue sellado.** El programa se niega a bajar velas posteriores al fin de desarrollo.
- Universo: 10 monedas, 1h y 4h. 18.240 evaluaciones (1h 14.600, 4h 3.640; 1.824 por moneda; primera 2021-03-01, última 2024-06-29). Horizonte 20 velas. Costo 0,25 % ida y vuelta.
- Estadística: bootstrap por bloques de un día, 2000 réplicas, p unilateral; Benjamini-Hochberg q = 0,05 sobre 16 pruebas (umbral de la primera: 0,003125).

## Veredicto

**0 de 16 pruebas pasan. El p más chico es 0,53.** Refutado en desarrollo: ningún motivo de la lectura, ni su suma, ni sus escenarios anticipan el retorno a 20 velas. Los 11 IC medidos son negativos (leve reversión, no significativa como hipótesis de continuación). No hay candidato para el holdout, que no se abre.

Reparto de lecturas: neutral 8.531, alcista 5.455, bajista 4.254.

## Tabla

| Prueba | Qué mide | n | IC / estadístico | p | EV neto % | PF | Gana % |
|---|---|---|---|---|---|---|---|
| H1.1 | Tendencia de la temporalidad | 11.200 | −0,0106 | 0,703 | +0,004 | 1,00 | 47,3 |
| H1.2 | Tendencia diaria | 10.921 | −0,0010 | 0,530 | −0,042 | 0,98 | 49,0 |
| H1.3 | Tendencia semanal | 4.564 | −0,0395 | 0,960 | −0,377 | 0,76 | 48,4 |
| H1.4 | Tendencia mensual | 0 | sin datos | — | — | — | — |
| H1.5 | Pendiente de las últimas velas | 7.437 | −0,0221 | 0,817 | −0,079 | 0,96 | 47,7 |
| H1.6 | Estructura de giros (HH/HL, LH/LL) | 11.181 | −0,0158 | 0,836 | −0,193 | 0,90 | 48,6 |
| H1.7 | Ruptura del último giro | 4.845 | −0,0500 | 0,970 | −0,081 | 0,96 | 45,2 |
| H1.8 | Divergencia de RSI | 2.219 | −0,0441 | 0,933 | −0,545 | 0,73 | 48,6 |
| H1.9 | Volumen | 8.428 | −0,0052 | 0,614 | −0,053 | 0,97 | 48,7 |
| H1.10 | Precio contra el punto de control | 15.667 | −0,0068 | 0,654 | −0,050 | 0,97 | 48,3 |
| H1.11 | Patrones activos | 13.479 | −0,0097 | 0,766 | −0,298 | 0,86 | 48,8 |
| H1.12 | Líneas de tendencia | 4.635 | −0,0269 | 0,907 | −0,152 | 0,92 | 47,6 |
| H2 | Operar a favor del sesgo | 9.709 | EV | 0,537 | −0,009 | 1,00 | 43,2 |
| H3 | Operar el escenario cuando se activa | 10.838 | EV | 1,000 | −0,333 | 0,77 | 41,5 |
| H4 | Retesteo contra ruptura simple | 4.261 | dif. −0,552 % | 0,980 | — | — | — |
| H5 | Cantidad de toques de la línea | 13.667 | −0,0131 | 0,897 | — | — | — |

Baseline: el retorno medio a 20 velas de todas las evaluaciones fue +0,212 % (mercado alcista en el período). H2 bruto: largos n 5.455, +0,457 %; cortos n 4.254, −0,035 %. El lado largo cobra la deriva del mercado, no una ventaja de la lectura; neto de costos y con el lado corto, la lectura queda en cero.

H4: tras retesteo (n 2.590) el retorno medio fue −0,105 %; tras ruptura simple (n 1.671), +0,447 %. El retesteo no mejora a la ruptura; apunta al revés, sin significación.
H2 neto por lado (bruto menos costo, derivado, no es una prueba aparte): largos +0,207 %, cortos −0,285 %.

H5: retorno medio a favor de la línea vigente por toques: 1 → −0,732 % (n 7); 2 → −0,081 % (n 7.086); 3 → −0,137 % (n 3.312); 4 o más → +0,075 % (n 3.262). Más toques no anticipan mejor.

## Hallazgo sobre el instrumento

H1.4 (tendencia mensual) quedó con n = 0. Causa: `trendOf` en `portal/lib/analyzer.ts`, con menos de 200 velas, usaba el precio como EMA200, y con eso las condiciones de alcista y bajista eran imposibles. La tendencia mensual (y la semanal de activos con menos de 200 semanas) siempre daba "lateral". Se corrige después de la medición: sin EMA200 la tendencia sale de precio, EMA20 y EMA50. **El motivo mensual corregido no está medido** y la interfaz lo rotula "sin medir". La prueba H1.4 cuenta como no pasada (insuficiente) dentro de las 16.

## Consecuencia aplicada (la fijada en el preregistro)

- La lectura queda como dibujo descriptivo, rotulada "sin validar", y no se usa para abrir posiciones. El veredicto de Analizar sigue saliendo solo de `evidence-e23.json`; hoy es siempre "Sin señal".
- La interfaz muestra la frecuencia medida: el sesgo con su resultado de H2, los escenarios y las cajas de objetivo con el de H3, cada motivo con lo que dejó seguirlo.
- La interfaz deja de sugerir que el retesteo o los toques dan más fuerza: se muestran como descripción, con la aclaración medida.
- Interpretación de la cláusula: el preregistro dice que los motivos que no informan "salen de la suma" y también que "si nada pasa, la lectura queda como dibujo descriptivo". Como no informa ninguno, se aplica la segunda: el sesgo se sigue calculando con la suma original, solo como descripción, y el título pasa a "Lectura: sesgo … (sin validar)". No entra en el veredicto ni abre posiciones.
- Los números de E24 se muestran solo en su alcance (cripto, 1h y 4h). En otras temporalidades o mercados cada motivo figura "sin medir".
- La corrección de `trendOf` cambia el cálculo del sesgo en gráficos con temporalidades mayores de menos de 200 velas (mensual siempre; semanal o diario de activos nuevos): esos motivos ahora pueden sumar ±1. Esa regla es posterior a la medición y cada uno de esos motivos figura "sin medir"; el resultado de H2 corresponde al sesgo anterior a la corrección.
- Números en `portal/lib/evidence-e24.json`, única fuente (`portal/lib/evidenceE24.ts`).

## Límites

- Solo desarrollo, solo cripto, solo 1h y 4h, horizonte 20 velas, período mayormente alcista. No dice nada de otros horizontes ni de temporalidades diarias.
- La lectura no incluye datos de derivados (funding, long/short), que el navegador no alcanza desde el portal.
- Los registros crudos quedaron en el almacenamiento local de la pestaña usada para medir y no están versionados; lo versionado es el resumen de esta tabla.

- `research/e24/e24.ts` importa el analizador vivo, que desde este cambio tiene `trendOf` corregido. El registro de lo que se midió es el bundle versionado (sha256 de arriba); reconstruirlo desde la fuente mediría otro código.

## Próximo paso

La geometría del gráfico de precio (tendencias, giros, líneas, patrones, divergencias) ya fue medida dos veces (E23 y E24) sin ventaja. La línea que sigue no es otro dibujo: es información que el precio no trae (posicionamiento en derivados, E22; microestructura, E17) y el esquema multitemporal por activo (E25).

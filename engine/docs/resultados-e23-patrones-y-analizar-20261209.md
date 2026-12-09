# Resultados E23 · Patrones y "Analizar" del portal · 2026-12-09

Preregistro: `prereg-e23-patrones-y-analizar-20261209.md` (commit 228e894, antes de bajar datos).
Código: `research/e23/e23.ts`; corrió el bundle de ese commit (sha256 0d2fb043…eacb, verificado en el navegador antes
de ejecutar) en la PC de Nelson contra data-api.binance.vision. Detectores del portal sin modificar (main c7c90ae),
hoy congelados en `research/e23/frozen/`. Corrida de desarrollo terminada 2026-12-09T10:44:15Z, 183.546 eventos, 267 s.
Datos: Binance spot 1h (51.994 velas por moneda, 2021-01-01 → 2026-12-08), 4h agregado; 10 monedas.
Desarrollo: entradas 2021-03-01 → 2024-06-30. **Holdout 2024-07 → 2026-12 NO abierto** (nada pasó desarrollo).
Costo 0,25 % ida y vuelta. p = bootstrap unilateral por día. BH q 0,05 sobre 19 unidades con n ≥ 100.

## Resultado: H1 REFUTADA en desarrollo. 0 de 19 unidades pasan.
| unidad | n | % acierto (IC95) | gan. media | pérd. media | EV neto | PF | p | 1h EV (n) | 4h EV (n) |
|---|---|---|---|---|---|---|---|---|---|
| Analizar BUY | 3012 | 43,8 (42,1–45,6) | +3,37 | −2,70 | −0,041 | 0,97 | 0,642 | −0,160 (2453) | +0,484 (559) |
| Analizar SELL | 967 | 42,6 (39,5–45,7) | +2,56 | −2,49 | −0,336 | 0,76 | 0,966 | −0,344 (827) | −0,292 (140) |
| Doble piso ↑ | 409 | 59,9 (55,1–64,5) | +3,84 | −6,45 | −0,284 | 0,89 | 0,794 | −0,300 (171) | −0,273 (238) |
| Doble techo ↓ | 1015 | 62,2 (59,1–65,1) | +3,59 | −5,85 | +0,015 | 1,01 | 0,496 | +0,139 (565) | −0,140 (450) |
| Hombro-cabeza-hombro ↓ | 1001 | 49,4 (46,3–52,4) | +4,19 | −4,12 | −0,020 | 0,99 | 0,542 | −0,222 (783) | +0,708 (218) |
| HCH invertido ↑ | 361 | 50,7 (45,6–55,8) | +3,52 | −4,28 | −0,322 | 0,85 | 0,875 | −0,455 (307) | +0,432 (54) |
| Triple piso ↑ | 8703 | 58,0 (57,0–59,0) | +2,17 | −3,71 | −0,299 | 0,81 | 1,000 | −0,311 (7577) | −0,217 (1126) |
| Triple techo ↓ | 4992 | 60,2 (58,9–61,6) | +2,37 | −3,94 | −0,139 | 0,91 | 0,892 | −0,155 (4252) | −0,047 (740) |
| Proyección alcista | 14957 | 44,3 (43,6–45,1) | +4,81 | −3,39 | +0,246 | 1,13 | 0,047 | −0,043 (11977) | +1,409 (2980) |
| Proyección bajista | 14744 | 44,6 (43,8–45,4) | +3,71 | −3,77 | −0,430 | 0,79 | 0,992 | −0,348 (11695) | −0,746 (3049) |
| Envolvente bajista | 32506 | 44,2 (43,7–44,7) | +2,70 | −2,74 | −0,339 | 0,78 | 1,000 | −0,319 (25891) | −0,416 (6615) |
| Envolvente alcista | 31430 | 43,5 (43,0–44,1) | +2,92 | −2,55 | −0,170 | 0,88 | 0,993 | −0,210 (25140) | −0,008 (6290) |
| Nube oscura ↓ | 5138 | 46,7 (45,4–48,1) | +2,80 | −3,00 | −0,285 | 0,82 | 0,996 | −0,230 (4090) | −0,501 (1048) |
| Martillo ↑ | 6818 | 43,2 (42,0–44,3) | +2,65 | −2,44 | −0,246 | 0,82 | 1,000 | −0,225 (5619) | −0,349 (1199) |
| Harami bajista | 22992 | 45,9 (45,3–46,6) | +2,46 | −2,73 | −0,347 | 0,77 | 1,000 | −0,321 (18585) | −0,456 (4407) |
| Harami alcista | 23309 | 44,8 (44,1–45,4) | +2,83 | −2,56 | −0,150 | 0,89 | 0,980 | −0,189 (18636) | +0,002 (4673) |
| Marubozu bajista | 2565 | 43,7 (41,8–45,6) | +3,02 | −3,24 | −0,501 | 0,73 | 0,996 | −0,401 (2182) | −1,071 (383) |
| Marubozu alcista | 3481 | 47,9 (46,3–49,6) | +3,30 | −2,63 | +0,211 | 1,15 | 0,043 | +0,116 (2879) | +0,663 (602) |
| Estrella fugaz ↓ | 4860 | 44,5 (43,1–45,9) | +2,55 | −2,65 | −0,340 | 0,77 | 1,000 | −0,289 (4142) | −0,631 (718) |
Menor p: 0,043 (Marubozu alcista) y 0,047 (proyección alcista); umbral BH para el primero: 0,05/19 = 0,0026. No pasan.
Baseline (entrar al azar): EV neto ≈ −0,25 %. La mayoría de las unidades queda en el entorno de ese valor: EV bruto ≈ 0.

Unidades con n < 100 (no elegibles, sin conclusión): canal descendente ↑ n 66 EV +1,20 % (p 0,17); canal ascendente ↓
n 73 EV −2,50 %; cuña ascendente ↓ n 82 EV −5,97 %; cuña descendente ↑ n 46 EV −2,59 %; ABCD ↓ n 5; ABCD ↑ n 8;
Butterfly ↓ n 3 / ↑ n 1; Gartley ↓ n 2. Banderas, banderín, rectángulo, piso redondeado y diamante: 0 eventos operables.
"No operables" (el patrón se confirma con el precio ya más allá del stop o del objetivo): triple techo 4854, triple
piso 2856, doble techo 628, doble piso 439, HCH 311, HCH invertido 239, cuña descendente 191, cuña ascendente 91.
Subconjunto "fresco" (último pivote ≤ 30 velas, descriptivo): doble techo n 325 EV −0,046; doble piso n 88 EV −0,106;
HCH n 404 EV −0,217; HCH inv. n 72 EV −0,210; triple piso n 3375 EV −0,270; triple techo n 672 EV +0,077. Tampoco.

## H2 · score contextual de Analizar · REFUTADA
n 45.259, IC de Spearman −0,017 (p 0,98). EV neto por tramo: < 40 → −0,19 % (n 810); 40–60 → −0,19 % (n 34.135);
60–75 → −0,13 % (n 10.314); ≥ 75 → 0 casos en 3,3 años ("Entrada fuerte" y "Alta certeza" nunca aparecieron).
El score no ordena nada.

## H3 · banda de la proyección · CALIBRADA
Banda con tendencia (la preregistrada): contiene el cierre a 20 velas el 66,3 % de las veces (IC 65,9–66,6; n 72.750).
Extensión descriptiva posterior al preregistro (misma muestra, mismas velas): banda plana centrada en el último cierre,
mismo ancho: 71,9 % (IC 71,6–72,2). La tendencia proyectada no mejora la banda; la empeora.

## Lectura
- Los patrones chartistas aciertan seguido (58–62 % en dobles y triples) pero la pérdida media es 1,6–1,7 veces la
  ganancia media: el stop del propio patrón queda lejos y el objetivo cerca. Después de costos no queda nada.
- Los patrones de velas y el BUY/SELL de Analizar rinden lo mismo que entrar al azar.
- Lo único del portal que se sostiene es la banda de volatilidad, que describe rango y no dirección.
- Pistas no significativas para seguir en sombra, sin operar: Marubozu alcista y proyección alcista en 4h (podrían ser
  solo el sesgo alcista de 2021–2024), canal descendente ↑ (n 66).

## En vivo (prospectivo, descriptivo; consulta del 09/12 sobre pattern_triggers, 1h a 12 velas, costo 0,25 %)
auto_analyzer (patrones chartistas del motor): n 211 en 9 días, 36,0 % acierto, EV −1,15 %, PF 0,51.
candle_watcher (velas/BOS/FVG): n 213 en 9 días, 51,2 %, EV +0,30 %, PF 1,27 (casi todos cortos en un mercado en baja).
Un solo régimen y eventos agrupados: no concluye nada, pero no contradice lo histórico. Queda como vista
`v_pattern_shadow_stats` (migración 022) y el portal la muestra al lado de cada patrón.

## Limitaciones declaradas (observadas por el validador independiente)
- Hora del preregistro: el texto dice "~10:45 UTC"; la hora real es la del commit 228e894 (10:25:57 UTC según el reloj
  del contenedor), anterior a la corrida (terminó 10:44:15 UTC según el reloj del navegador).
- Las entradas de los últimos días de desarrollo (hasta 48 velas antes de 2024-07-01) se resuelven con precios que ya
  caen en el período de holdout. Es un solape mínimo de resultados, no de señales; no se usó para decidir nada.
- Las muestras se solapan (resultados a 20 velas cada 5 velas; los mismos movimientos en 1h y 4h): los IC de la
  cobertura son más angostos de lo real y los p de proyección/Analizar son optimistas. Como nada pasa y la cobertura
  está lejos de los bordes (60–73 %), las conclusiones no cambian.
- La cobertura de la banda plana se calculó a mano en el navegador sobre los mismos datos; el cálculo quedó después
  en `research/e23/e23.ts` (`E.flatCoverage`), no en el bundle que corrió.
- La medición usó ventanas de 500 velas cerradas, cripto, 1h y 4h. El portal analiza la cantidad de velas elegida
  (200–1000) y otros activos y temporalidades: ahí la estadística se muestra con un aviso de que es orientativa.
  Los patrones "en formación" muestran la estadística de cuando se confirman.

## Decisiones (las del preregistro)
- Analizar deja de emitir BUY/SELL, "confianza %", fases y score. Muestra contexto, lo que hay en el gráfico con su
  estadística medida, y "Sin señal" salvo que algo activo tenga ventaja validada.
- Patrones: solo los vigentes (máx. 3), en gris cuando no tienen ventaja medida, con n / acierto / EV / PF a la vista.
- Proyección: se dibuja la banda plana (71,9 % medido), sin línea de dirección.
- Holdout E23 sigue sellado.

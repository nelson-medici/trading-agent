# Resultados E31 · Capturador de oportunidades por eventos · 2026-12-10

Preregistro: `engine/docs/prereg-e31-capturador-eventos-20261210.md` (commit 51ab980, 11:11 UTC, antes de bajar datos).
Código: `research/e31/e31.js` (Chrome de Nelson, pestaña de data.binance.vision, archivo público de Binance).
Datos: 20 perps USDT, velas 5m + métricas 5m (OI, ratios largo/corto, flujo taker) + funding, 2022-06 → 2026-12-08.
Cobertura: ~475 mil velas por moneda (APT, ARB, 1000PEPE, INJ desde su listado); 0 errores de descarga.
Costo 0,14 % ida y vuelta + funding real. Inferencia por día UTC (eventos del mismo día agrupados).

## Veredicto: REFUTADO. 3 de 60 pasaron desarrollo y las 3 fallaron el holdout.

### Desarrollo (2022-07 → 2025-06): pasan 3/60 (BH q 0,05 + n, PF, monedas, dos mitades)
| prueba | lado | n | acierto | EV neto/trade | PF | p | exceso sobre deriva* |
|---|---|---|---|---|---|---|---|
| F1 barrida de largos (OI cae fuerte, precio cae) · 24 h | largo | 7743 | 51,6 % | +0,52 % | 1,33 | 0,0001 | +0,30 % (p 0,001) |
| F4 carga apalancada bajista (OI sube fuerte, precio cae) · 24 h | largo | 1497 | 53,2 % | +0,77 % | 1,45 | 0,002 | +0,52 % (p 0,003) |
| F7a top traders muy cargados de largos · 24 h | largo (seguir) | 528 | 55,3 % | +1,23 % | 1,95 | 0,00003 | +1,04 % (p 0,001) |
*Exceso = retorno del evento menos el de un largo al azar en la misma moneda y mes (control de tendencia alcista del período).
F7a dio positivo en los tres terciles de retorno 24 h previo (+0,75 / +1,86 / +1,06 %): no era solo tendencia.
Nota: F7a es lo opuesto a lo que sugería E21-B (contrarian). Con historia larga, seguir a los top traders cargados de largos fue mejor que ir en contra.
Las 57 restantes no pasan: ráfagas de flujo taker (F6), funding extremo (F5), barrida de cortos (F2) y cargas alcistas (F3) sin borde neto; a 1 h y 4 h ningún evento le gana al costo.

### Holdout (2025-07 → 2026-12-08, abierto una vez 11:45 UTC, Bonferroni 0,05/3)
| prueba | n | acierto | EV neto/trade | PF | p | exceso sobre deriva |
|---|---|---|---|---|---|---|
| F1 · 24 h | 3699 | 48,0 % | −0,07 % | 0,95 | 0,18 | +0,31 % (p 0,010) |
| F4 · 24 h | 936 | 45,2 % | −0,26 % | 0,85 | 0,33 | +0,31 % (p 0,038) |
| F7a · 24 h | 460 | 39,3 % | −0,78 % | 0,60 | 0,96 | −0,26 % |
Ninguna pasa. F7a se dio vuelta por completo. F1 y F4 siguen ganándole a un largo al azar por ~0,3 % en 24 h en los dos períodos,
pero en un mercado lateral/bajista eso no alcanza para cubrir costo y funding: el "borde" de desarrollo era mayormente la deriva alcista 2023-24.

## Qué se aprende
1. La información de derivados (OI, posicionamiento, flujo, funding) no da por sí sola eventos con ganancia neta a 1-24 h. Se suma a E21 y E28.
2. Sí queda una señal informativa débil y estable: después de una barrida de OI con caída (F1/F4), un largo rinde ~0,3 % más que un largo al azar,
   en los dos períodos. No sirve sola. Puede servir como filtro de los largos que ya existen (atrapa-mechas E30, acumulación core E26).
   Es una hipótesis nueva y el holdout ya se usó, así que solo se puede probar hacia adelante.
3. Exploratorio, post-hoc (no valida nada): F4 cuando ≥ 6 monedas cargan OI cayendo a la vez dio +5,98 % (n 82) en desarrollo y +1,69 % (n 85) en holdout.
   Muestra chica y elegida mirando el holdout: queda como hipótesis para la sombra.

## Sombra en vivo (Parte B, PR 27, merge 4093849)
El escáner registra los 10 eventos de E31 + liquidaciones (F8) y libro (F9) desde el próximo reinicio del motor, en `event_shadow_signals`
y `v_event_shadow_stats`, con resumen diario en alerts. Hipótesis prospectivas registradas hoy, a evaluar con 60 días de sombra:
- **E31-P1:** largos tras F1/F4 le ganan a la deriva (exceso > 0, p ≤ 0,05 por día). Si pasa, se prueba como filtro de E30 en el sandbox.
- **E31-P2:** F4 con amplitud ≥ 6 monedas en ±1 h, largo 24 h, EV neto > 0 y PF > 1,2.
- **E31-P3:** F8 (liquidaciones) y F9 (libro), las únicas familias sin historia: mismos criterios que la Parte A, con BH sobre sus 12 pruebas.

# E17 — Microestructura (libro, flujo agresor, liquidaciones, funding): preregistro

Escrito: 2026-12-07 15:40 UTC, antes de que exista ningún dato grabado (el grabador `src/research/book_recorder.py`
existía desde el 03/12 pero nunca se encendió en la notebook: `engine/data/` no tiene carpeta `book`).

## Motivo
E14/E15/E16 (07/12) y el estudio de microflujo (03/12) agotaron precio + velas + flujo de velas de 1m: ninguna regla paga
costos. La lección del 04/12 dice que el salto necesita información nueva. El libro de órdenes, el flujo por segundo, las
liquidaciones y el funding no tienen historia pública gratuita: se graban hacia adelante.

## Qué se graba (desde el despliegue de este cambio)
Por símbolo y segundo (BTC ETH SOL XRP DOGE BNB /USDT spot): punta, spread, microprecio, desbalance a 1/5/10/20 niveles,
profundidad USD, flujo agresor comprador/vendedor, VWAP de operaciones. Todas las liquidaciones de futuros USDT-M. Cada 60 s:
mark, índice, funding y open interest de futuros de esos 6. CSV diario comprimido en `engine/data/book/` (no versionado).
El grabador arranca solo con `launch-engine.ps1` y el job `recorder_health` avisa en `alerts` si se detiene.

## Hipótesis (todas con datos grabados, nada retrospectivo)
Retorno = cambio del precio medio (mid) en el horizonte h, h ∈ {60 s, 300 s, 900 s}.
- **H1 (información)**: score lineal fijo s = imb10 + flujo neto normalizado de los últimos 60 s
  ((buy − sell) / (buy + sell)) predice el signo del retorno a h. Métrica: AUC por símbolo; muestras cada 10 s.
- **H2 (economía)**: regla maker. Cuando s está en el decil superior (inferior) del período de desarrollo, se pone una
  orden límite en el bid (ask); llenado si una operación agresora cruza ese precio dentro de 10 s; salida a los 300 s con
  costo taker. Costo total 0,12 % (0,02 maker + 0,10 taker) y sensibilidad 0,15 % ida y vuelta (0,075 % por lado con descuento BNB).
- **H3 (liquidaciones)**: tras una ráfaga de liquidaciones de largos (suma USD de 5 min en el percentil 99 de su símbolo),
  el retorno a 15 y 60 min es positivo (reversión). Simétrico para cortos.
- **H4 (funding, solo descriptivo)**: funding en los extremos (p5/p95) como contexto del retorno a 4–24 h. Pocos casos;
  no cuenta para aceptación.

## Partición, calendario y aceptación
- Datos válidos: días UTC con ≥ 90 % de los segundos grabados en al menos 5 de los 6 símbolos; las fechas de desarrollo y
  holdout son las mismas para todos los símbolos (en un símbolo se excluyen sus días con < 90 %).
- **Desarrollo**: primeros 21 días válidos. Se fijan ahí los umbrales de decil/percentil. **Holdout**: los 14 días
  válidos siguientes, sellado hasta la evaluación; un solo acceso, registrado.
- **Evaluación**: primera sesión semanal después de reunir 35 días válidos (estimado: 2027-01-11). Si no se llega, se
  posterga de a 7 días; si el 2027-02-28 no hay 35 días válidos, se evalúa con lo que haya y se declara no concluyente.
- Estadística: BH q = 0,05 sobre todas las pruebas de H1–H3 (6 símbolos × 3 horizontes para H1; 6 × 2 costos para H2;
  6 × 2 horizontes × 2 lados para H3). Bootstrap de bloques por hora para p e IC.
- **H1 informativa**: AUC holdout ≥ 0,55 en ≥ 4 de 6 símbolos, sobreviviendo BH.
- **H2 / H3 aprovechables**: EV neto > 0 con IC 95 % > 0 en holdout, n ≥ 100 operaciones, sobreviviendo BH.
- Nota: con umbral p99 y 14 días de holdout, H3 puede quedar sin potencia; en ese caso se declara no concluyente.
- Lo aprovechable pasa a shadow prospectivo con preregistro propio; nunca directo a operativo.

## Lo que este cambio NO hace
No opera, no toca capital ni el ledger, no usa credenciales (solo datos públicos), no escribe archivos versionados.

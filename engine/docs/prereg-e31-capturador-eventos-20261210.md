# Preregistro E31 · Capturador de oportunidades por eventos · 2026-12-10 (escrito ANTES de bajar o mirar los datos)

Origen: propuesta aprobada por Nelson el 10/12 ("si"). Los patrones de gráfico (E14, E19, E23, E24, E27) están refutados;
lo único que sobrevivió es el atrapa-mechas E30 (precio solo). E31 mide si la información que el precio NO trae
(open interest, posicionamiento, flujo agresor, funding, liquidaciones, libro) marca eventos con ganancia neta, en ambos
sentidos (largo y corto en perps).

Dos partes:
- **A. Histórica (este documento decide):** familias con historia pública (OI, ratios largo/corto, flujo taker, funding).
- **B. Sombra prospectiva (en vivo, motor):** las mismas familias más las que no tienen historia (liquidaciones, libro de
  órdenes). Se registran todos los eventos, con resolución determinística y costos, desde el próximo reinicio del motor.
  Solo informa; su evaluación es a 30 días con estos mismos criterios.

Relación con otros trabajos: no repite E30/E30b (mecha por precio; aquí se reporta aparte si el OI agrega algo a la caída
de precio). E7 ("ratio largo/corto contrarian", BACKLOG E22) queda incluido como familia F7, con la misma regla y el control
de tendencia que pedía el backlog. E17 (libro/flujo grabado, 6 símbolos) sigue con su propio preregistro; la sombra en vivo
de E31 no lo reemplaza.

## Datos (Parte A)
- `data.binance.vision` (archivo público de Binance, sin credenciales), desde el Chrome de Nelson (misma-origen):
  `futures/um/daily/metrics` (5m: open interest, ratio de cuentas top traders, ratio de posiciones top traders, ratio de
  cuentas global, ratio de volumen taker) y `futures/um/monthly/klines/5m` (OHLCV + volumen comprador agresor) y
  `futures/um/monthly/fundingRate`.
- Universo fijo (20 perps USDT): BTC ETH SOL XRP DOGE BNB ADA LINK AVAX LTC DOT TRX ATOM NEAR FIL APT ARB OP INJ 1000PEPE.
  Una moneda participa desde que tiene 30 días de métricas previas.
- **Desarrollo:** 2022-07-01 → 2025-06-30. **Holdout sellado:** 2025-07-01 → 2026-12-08; se abre UNA vez y solo para lo que
  pase desarrollo. Todo acceso al holdout se registra en `engine/docs/trial_registry.jsonl`.

## Sin mirar el futuro
- Cada vela de 5m `t` (apertura `t`, cierre `t+5m`) se asocia a la métrica con `create_time = t+5m`. La entrada es a la
  APERTURA de la vela `t+10m` (una vela de demora adicional, por si la métrica se publica tarde).
- z-scores con media y desvío de los 30 días PREVIOS (ventana móvil, sin incluir la vela actual).
- Funding: el evento se mide con la tasa YA liquidada en el corte de 8 h; entrada a la apertura de la vela siguiente al corte.

## Familias de eventos (umbrales fijos ex ante)
ΔOI15 = log(OI_t / OI_{t−15m}); ΔOI60 igual a 1 h; r15/r60 = retorno logarítmico del precio en 15 m / 1 h;
flujo15 = log(compra agresora / venta agresora) sumado en 3 velas; z(·) sobre 30 días previos.

| id | evento | lado "fade" (hipótesis principal) | lado "follow" |
|---|---|---|---|
| F1 | barrida de largos: z(ΔOI15) ≤ −4 y r15 < 0 | largo | corto |
| F2 | barrida de cortos: z(ΔOI15) ≤ −4 y r15 > 0 | corto | largo |
| F3 | carga apalancada alcista: z(ΔOI60) ≥ +4 y r60 > 0 | corto | largo |
| F4 | carga apalancada bajista: z(ΔOI60) ≥ +4 y r60 < 0 | largo | corto |
| F5a | funding extremo positivo: tasa liquidada ≥ +0,05 % | corto | largo |
| F5b | funding extremo negativo: tasa liquidada ≤ −0,03 % | largo | corto |
| F6a | ráfaga compradora: z(flujo15) ≥ +4 | corto | largo |
| F6b | ráfaga vendedora: z(flujo15) ≤ −4 | largo | corto |
| F7a | multitud cargada de largos: z(ratio de cuentas top traders) ≥ +3 | corto | largo |
| F7b | multitud cargada de cortos: z(ratio de cuentas top traders) ≤ −3 | largo | corto |

Enfriamiento: después de un evento de una familia en una moneda, la misma familia no vuelve a disparar en esa moneda por 4 h.

## Operación medida
Entrada a mercado (regla de arriba), salida a mercado al cierre de la vela que completa H ∈ {1 h, 4 h, 24 h}. Sin stop ni
objetivo (se mide el evento, no una gestión). Costo: 0,07 % por lado (taker 0,05 % + slippage 0,02 %) = 0,14 % ida y vuelta.
Funding: se descuenta el funding real de cada corte de 8 h que caiga dentro de la operación (el largo paga funding positivo).

Pruebas: 10 eventos × 2 lados × 3 horizontes = **60**.

## Estadística y criterios
- Unidad de inferencia: el DÍA UTC (los eventos de varias monedas el mismo día están correlacionados, sobre todo en cascadas).
  Por prueba: media de los retornos netos de cada día con eventos; t de una cola sobre las medias diarias (media > 0).
- **Pasa desarrollo:** BH q 0,05 sobre las 60, n ≥ 100 trades, EV neto > 0, PF > 1,1, positivo en ≥ 60 % de las monedas con
  ≥ 5 eventos y positivo en las dos mitades del período (2022-07→2023-12 y 2024-01→2025-06).
- **Pasa holdout:** media diaria neta > 0 con p ≤ 0,05 / k (Bonferroni sobre las k que lleguen) y PF > 1.
- Baseline: retorno de entrar en el mismo lado en momentos al azar del mismo activo y mes (se reporta, el criterio absoluto
  es EV neto > 0). Control de tendencia (F7, pedido de E22): se reporta el EV de F7 dentro de los terciles de r de 24 h previo.
- Comparación con E30 (informativa, no decide): F1 contra "caída de precio de igual tamaño sin barrida de OI".
- Se reportan también acierto, ganancia y pérdida media, PF, cobertura (eventos/día) y el peor día.

## Qué pasa con el resultado
- Lo que pase holdout entra al sandbox virtual (libro propio en `sandbox.book`, USD 100 virtuales) y, con 30 días de sombra
  positivos, se propone para el portafolio por la compuerta.
- Lo que no pase queda registrado como refutado; la Parte B (sombra en vivo) sigue midiendo hacia adelante sin capital.
- Ejecutabilidad: con USD 100 por vertical el nocional mínimo de perps (5 USDT la mayoría; BTC 100, ETH 20) limita BTC/ETH.

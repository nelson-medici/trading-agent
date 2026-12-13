# E13-S — Sombra prospectiva del escalonado en capitulación BTC/ETH (preregistro)

Escrito: 2026-12-13 (sesión semanal 2026-W50), **antes de escribir el código**. Continúa el preregistro
`prereg-e13-capitulacion-escalonada-20261207.md` (v1.1), que fijó: "si pasa desarrollo → sombra prospectiva con capital
virtual USD 100 independiente; decisión al llegar a 8 eventos prospectivos".

## Resultado de desarrollo que habilita este paso (corrida única en la notebook, alerta research 2026-12-07 14:50 UTC)
- Desarrollo 2017-08-17 → 2024-11-30, BTC+ETH 1h: 103 eventos, 67 fechas independientes, huecos > 1 h: 28 por activo.
- H1 (Δ escalonado − entrada única, sobre capital desplegado): +0,82 pp, p = 0,0173 < α 0,025 → **pasa**.
- H2 (escalonado > 0): media +1,25 %, p = 0,144 → **no significativo**. Entrada única (base a): +0,43 %.
- Criterios de "pasa a sombra" (fechas ≥ 20, H1, peor evento no peor que (a), Δ > 0 en ambas mitades): todos verdaderos.
- Lectura: escalonar consigue mejor precio que entrar todo en el primer cruce; que el evento en sí gane plata NO está
  demostrado. Por eso es sombra y no Core. Contexto vivo: `bounce` (entrada única, la base a) cerró 2/2 perdedores en W50.

## Qué se mide (reglas idénticas a v1.1, sin cambiar ningún umbral)
- Activos BTC/USDT y ETH/USDT, velas 1h de Binance spot CERRADAS. z24 = retorno log 24 h / (σ horaria 720 velas · √24).
- Evento: primer cierre con z24 ≤ −3 tras el cooldown (72 h desde el fin del evento anterior). Tramos al cerrar con
  z ≤ −3 / −4,5 / −6, entrada a la apertura de la vela siguiente, nocional igual por tramo. Salida de todos al cierre de
  la vela 72 h después del último cruce; stop −18 % sobre el precio medio (media armónica). Costo 0,20 % por tramo.
- Base (a) en paralelo sobre el mismo evento: todo en T1, salida al cierre T1+72 h, mismo stop.
- Capital virtual independiente USD 100 (30 % = USD 30 por evento y activo, USD 10 por tramo). No toca pools, ledger,
  Savings ni el broker.
- Solo cuentan eventos cuyo cruce T1 cierra **después** del inicio de la sombra (primera corrida tras el despliegue,
  guardado en cada fila). Ningún evento anterior se rellena.

## Implementación (para que el código no pueda elegir resultados)
- La lógica de evento/tramos/salida es la misma función del backtest (se reutiliza o se copia con test de equivalencia
  contra `scripts/backtest_e13_ladder.py` en datos sintéticos). Se agrega una variante que devuelve el estado parcial de
  un evento en curso cuando se acaban las velas.
- Job horario (minuto :04) en el motor: baja ~1000 velas 1h cerradas por activo, detecta eventos, inserta/actualiza la
  fila del evento en una tabla propia. Una fila cerrada no se modifica nunca más (inmutable); si una recomputación
  posterior difiere, se registra un warning y gana la fila guardada.
- Config `e13_shadow` (enabled por defecto vía migración; rollback enabled=false). Alerta research al abrir y al cerrar
  un evento.

## Criterio de decisión (el de v1.1, sin cambios)
- Al llegar a **8 eventos prospectivos cerrados**: si la media neta del escalonado (capital desplegado) > 0 **y** >
  media de la base (a) en esos mismos eventos → se propone para Core por la compuerta (con nuevo preregistro de tamaño).
  Si no, se descarta. Informativo: % positivos con Wilson 95 %, peor evento, MAE.
- Frecuencia esperada: 103 eventos en 7,3 años ≈ 14/año entre los dos activos → 8 eventos en ~6–8 meses. Revisión
  descriptiva en cada semanal; ninguna regla cambia antes de los 8 eventos.

## SC-1a — preregistro prospectivo derivado de la búsqueda semanal (sin código: se mide con `predictions`)
Búsqueda W50 sobre 1451 predicciones `scoring` resueltas (106 pruebas, BH q 0,05): el único corte que pasó BH en el
total y repitió dirección en la semana siguiente a la de descubrimiento es **RSI < 40** (todo: 37,7 % vs 25,5 %;
descubrimiento ≤ W49: 35,9 % n 117; W50: 39,8 % n 98 vs 29,2 % resto). EV neto de seguir el sesgo ahí: −0,32 % total,
+0,20 % en W50 (p 0,12). ADX < 20 / 30+, volumen y hora pasaron BH en descubrimiento y NO repitieron en W50.
- Hipótesis: en predicciones `scoring` con `context.rsi < 40`, el acierto c/(c+e+p) es mayor que en el resto **y** el
  EV neto de seguir el sesgo a 4 h (−0,20 % de costo) es > 0.
- Datos: solo predicciones creadas desde 2026-12-14 00:00 UTC (no generaron la hipótesis).
- Evaluación única al llegar a n ≥ 200 con RSI < 40 o el 2027-02-14, lo que ocurra primero. Prueba: diferencia de
  proporciones unilateral α 0,025 y t unilateral de EV > 0 α 0,025 (dos pruebas, Bonferroni). Pasa solo si ambas.
- Advertencia declarada: el scoring es 100 % bullish desde W48; RSI < 40 en un sesgo único bullish es "comprar
  sobreventa", la misma familia que bounce/E13. Si pasa, no es una mejora del scoring sino otra medición de reversión.

## Enmienda de implementación v1.1 (2026-12-13, antes de desplegar; no cambia reglas)
- Ventana: ~2000 velas 1h por activo, en dos pedidos de 1000 (z24 necesita 720 velas de historia).
- Regla del ancla (reemplaza a MAX_REACH): solo se registran eventos nuevos cuya vela de cruce sea posterior o igual a la
  primera ANCLA de la ventana, o sea el fin de la primera racha de 144 velas (HOLD + COOLDOWN) consecutivas con z24
  válido y > −3; como todo cruce de cualquier tramo exige z ≤ −3, ningún evento anterior a la racha puede bloquear
  velas posteriores a ella, y la cadena de cooldowns calculada desde el ancla es exactamente la de la historia completa.
  Sin ancla no se registran eventos nuevos. Las filas ya guardadas se recomputan siempre, de forma aislada desde su T1.
  Tras una caída larga del motor (o una ventana corta) los eventos del rango [última vela procesada, ancla) se pierden
  y se avisa una vez con una alerta de nivel warn con ese rango exacto; nunca se rellenan ni se adivinan.
- La tabla manda el cooldown (event_end_ts de las filas guardadas); la última vela procesada se guarda en un archivo
  local del motor, no en la base.
- Las filas cerradas son inmutables por trigger (update y delete); si una recomputación difiere, gana la fila guardada.

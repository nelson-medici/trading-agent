# Lecciones → reglas operativas (2026-12-09)

Pedido de Nelson (09/12): "aplicar todo lo que veas, especialmente lo que nos evita perder, y más lo que nos da
ganancia". Auditoría 08/12: las lecciones quedaban documentadas sin cambiar reglas del motor.

## Estado de partida (equity_snapshots 2026-12-09 17:53 UTC)

Patrimonio 359,03 USD (−40,97 desde 400). Scalper 80,32 · Tactical 79,94 · Core 97,59 · Equities 98,67 · Savings 2,51.

Trades cerrados por fuente (tabla `trades`, todo el histórico):

| Fuente | n | Ganadores | P&L neto USD | Estado previo | Regla nueva |
|---|---|---|---|---|---|
| Score (core/tactical/equities, incl. etiquetas `core`, `tactical`, `equities`, `score_based`) | 13 | 0 | −11,05 | abría con capital | **sombra** |
| Estrategias `strategies.enabled` (donchian, ema_golden_pullback, orb_intraday, silver_bullet) | 5 | 0 | −4,17 | abrían con capital | **sombra** |
| Pattern trigger | 14 | 1 | −5,63 | ALERT_ONLY desde 29/11 | sin cambio |
| Bounce | 2 | 0 | −3,23 | vivo, ahora con filtro SMA200 (E18b) | sigue vivo (única con evidencia) |
| Scalper 1m | 81 | 8 | −18,98 | pausado 08/12 | sin cambio |

## Cambio en el motor (rama feat/entradas-sin-validar-a-sombra)

- `src/risk/entry_mode.py`: una fuente sin ventaja validada opera en sombra **por defecto**. Volver a vivo exige escribir
  `pools.<pool>.score_entries = "live"` o `strategies.enabled.<name>.mode = "live"` (rollback sin código ni reinicio).
- `jobs._evaluate_pool` y `jobs.evaluate_strategies`: los mismos filtros de siempre; al final la decisión se guarda con
  `status='shadow'` y no se ejecuta. Estrategias: una sombra por símbolo/estrategia cada 4 h; score: una decisión por símbolo/pool cada 4 h (cualquier fuente reciente la frena, igual que antes en vivo). El bounce ahora mira las últimas 100 decisiones (antes 5) para que las sombras no le oculten su disparo. Las sombras de equities intradía (salida al cierre) no entran en este resumen.
- `src/research/shadow_decisions.py` + job diario 00:50 UTC: resuelve cada sombra con velas 1h (stop/target de la
  decisión, salida a 72 h, stop primero si ambos en la misma vela, 0,1 % por lado) y publica el resumen por fuente en
  `alerts` category='research'.
- Migración 023: deja explícito `shadow` en config y en `evidence.registry` (no pisa un `live` puesto a mano).

### Criterio preregistrado para volver una fuente a vivo

Sombra resuelta con n ≥ 30 por fuente, EV neto > 0 con IC95 que excluya 0, PF > 1,2, sobreviviendo Benjamini-Hochberg
(q 0,05) entre las fuentes evaluadas; o backtest preregistrado con holdout sellado que cumpla lo mismo. Nada más.

## Posiciones heredadas en risk_off (H-ARB)

Abiertas hoy: AAPL (equities, score 70,3, stop 346,73, ~−0,29 USD al stop) y AMZN (equities, score 74,3, stop 257,39,
~−0,09 USD al stop). Ninguna cripto.

Decisión: **no cerrar a la fuerza**; siguen gestionadas por su stop/target. Evidencia: no hay backtest de una regla de
cierre por régimen (H-ARB sin preregistro); E24 mostró que cortar tras movimientos adversos se lleva el EV (25–42 % de
los parados rebotan); el riesgo restante es < 0,40 USD. Con el score en sombra no se generan herederas nuevas.
H-ARB queda en backlog: preregistro + backtest dev antes de cualquier regla.

## Revisión lección por lección (LECCIONES.md)

| Fecha · lección | Regla | Estado |
|---|---|---|
| 29/11 pattern triggers con score 0 (1G/19P) | triggers ALERT_ONLY | ya en código (trigger_monitor) |
| 03/12 velas TA-Lib 1h/4h/1d sin poder | no operan; candle_watcher solo alerta; PR 13 apagó avisos | ya en código |
| 03/12 flujo agresor 1m no paga | scalper pausado | config 08/12 |
| 04/12 features precio/volumen exprimidas | solo investigación (E17, H-DER) | decisión: no es regla operativa |
| 06/12 reversión diaria pierde | ninguna estrategia de reversión viva salvo bounce validado sobre SMA200 | cumplido |
| 07/12 KPI scoring 21,7 % | **score → sombra** | **este cambio** |
| 07/12 postmortems solo scalper | barrido cada 30 min (PR 8) | ya en código |
| 07/12 bounce 72 h y motor ciego | bounce usa ticker en vivo (no precio viejo); el resto de entradas quedan en sombra, así que un precio viejo ya no abre capital | decisión: sin guarda extra |
| 07/12 la nube no llega a Binance | infraestructura | n/a |
| 07/12 E14 velas intradía taker | no operar; scalper pausado | cumplido |
| 07/12 E15 score del scalper no es probabilidad | scalper pausado; alerta no se presenta como probabilidad | cumplido |
| 07/12 E16 horas/rupturas | nada vivo lo usa | cumplido |
| 07/12 scalper 1m taker prospectivo | pausado | config 08/12 |
| 08/12 bug lado tras breakeven | fix mergeado | ya en código |
| 08/12 E18 no comprar BTC/ETH bajo SMA200 | core por score (que compraba BTC/ETH sin ese filtro) → sombra; bounce filtra SMA200 | **este cambio** + E18b |
| 08/12 E18b rebote solo sobre SMA200 | `require_above_sma=True` | ya en código |
| 08/12 lecciones sin reglas | esta tabla | este documento |
| 09/12 E19 TA intradía sin borde | **estrategias donchian/ema/orb/silver → sombra** | **este cambio** |
| 09/12 E19b / E20 refutadas | nada vivo las usa | cumplido |
| 09/12 scalper pierde antes de comisiones | pausado | cumplido |
| 09/12 LAB-1M sin borde | no reactivar auto_start | cumplido |
| 09/12 cortos no salvan al scalper | pausado | cumplido |
| 09/12 E21-A funding/basis | no se usan como feature direccional | cumplido |
| 09/12 E21-C vender en la baja diario | la rama SHORT del score (risk_off + F&G < 25 bajo SMA200) queda en sombra | **este cambio** |
| 09/12 E21-B ratio long/short (preliminar) | E22 antes de usar | backlog |
| 09/12 E23 portal sin BUY/SELL | PR 12 | ya en código |
| 09/12 E24 stop tras caída / top-down | rebotes solo sobre SMA200; tesis piso = largo plazo escalonado | cumplido (bounce) |

## Lo que da ganancia

La única fuente con evidencia positiva fuera de muestra es el bounce sobre SMA200 (E18b: +5,04 %/evento, n 142,
p 0,0002). Sigue vivo. Todo lo demás pasa a medirse en sombra sin costo de capital: si alguna fuente muestra EV neto
positivo según el criterio de arriba, vuelve a vivo con un cambio de config.

## Efecto esperado

Con el comportamiento histórico (18 trades, 0 ganadores, −15,22 USD en ~12 días en vivo), estas fuentes dejan de
restar capital. El costo es oportunidad: si alguna tenía ventaja, se mide en sombra antes de volver.

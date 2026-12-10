# Preregistro E32 · vender subidas bruscas en régimen bajista · 2026-12-10 21:44 UTC

Escrito antes de bajar datos. No se modifica después de ver resultados.

## Hipótesis
En una moneda cuyo diario cierra bajo su SMA200 diaria (tendencia de fondo bajista), una subida brusca de d % en una hora
se revierte en las horas siguientes. Es el espejo del atrapa-mechas E30, que funciona en mercado alcista y pierde en
tramos bajistas. Los cortos de E30 SIN filtro de régimen fallaron (0/4 en desarrollo, 5 monedas 2022-07→2024-06); el
filtro de régimen nunca se probó.

## Regla
Universo: 20 perps USDT-M (BTC ETH SOL XRP DOGE BNB ADA LINK AVAX LTC DOT TRX ATOM NEAR FIL UNI AAVE BCH ETC XLM).
Datos: velas 5m de data.binance.vision (futures/um, mensuales + diarias de diciembre 2026). Diario = cierre UTC de las 5m.
Régimen: el último diario COMPLETO (día UTC anterior) cierra bajo la SMA200 de los 200 diarios completos anteriores.
Gatillo: venta límite a d sobre el cierre de 12 velas antes; se llena si la vela abre en o bajo el nivel y su máximo lo
atraviesa (llenado al nivel). Salida a mercado al cierre de la vela i + H. Una operación por moneda a la vez.
Costo: 0,095 % ida y vuelta (maker + taker + slippage + funding fijo), igual que el simulador del sandbox.

## Pruebas primarias (4, BH q 0,05)
S-d3-H1, S-d3-H4, S-d5-H1, S-d5-H4 (d = 3 % o 5 %; H = 12 o 48 velas).
Informativas (no cuentan para BH ni para decisión): L-d3-H4 y L-d5-H4 con régimen alcista (diario sobre SMA200). Ojo:
el período de holdout ya fue visto para largos sin filtro en E30/E30b, así que para largos el holdout está contaminado.

## Períodos
Desarrollo: 2023-01-01 → 2025-06-30. Holdout sellado: 2025-07-01 → 2026-12-09 (se abre una sola vez, solo para las
que pasen desarrollo).

## Criterio
Acierto = retorno neto > 0. Métricas: n, días distintos, acierto, ganancia y pérdida media, EV neto %/trade, PF,
exceso sobre deriva (corto aleatorio de igual H en la misma moneda y mismo día, régimen igual), p bootstrap unilateral
por conglomerados de día (5000).
Pasa desarrollo: EV > 0, p ≤ umbral BH, EV > 0 en ambas mitades (2023-01→2024-03 y 2024-04→2025-06), exceso sobre deriva
> 0 y n ≥ 100.
Pasa holdout: EV > 0, p ≤ 0,05 / (n.º de candidatas que pasaron desarrollo), exceso sobre deriva > 0.
Si pasa: libro en el sandbox (capital virtual), nunca directo al portafolio. Si no pasa: refutado y queda en LECCIONES.

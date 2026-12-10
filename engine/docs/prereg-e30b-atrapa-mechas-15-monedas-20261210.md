# Preregistro E30b · atrapa-mechas en 15 monedas nuevas · 2026-12-10 11:05 UTC (antes de bajar datos)

Objetivo: ver si la regla de E30 (pasó desarrollo y holdout en BTC ETH SOL XRP DOGE) generaliza a monedas que nunca se
miraron, y si así sube la frecuencia hacia operación diaria.
Regla IDÉNTICA a E30 d5-H4-largo (sin tocar nada): P_ref = cierre de hace 12 velas 5m; compra límite en P_ref·0,95 si la
vela abre en o sobre el nivel y su mínimo lo atraviesa; salida a mercado al cierre de la vela fill+48; una posición por
moneda. Costo 0,095 % ida y vuelta (maker 0,02 + taker 0,05 + slippage 0,02 + funding 0,005), igual que el sandbox.
Universo (perps USDT de Binance listados antes de 2022-07): BNB ADA LINK AVAX LTC DOT TRX ATOM NEAR FIL UNI AAVE BCH ETC XLM.
Período: 2022-07-04 → 2026-12-07 completo (estas monedas no se usaron en E30: todo es fuera de muestra para la regla).
Criterio principal (1 prueba): EV medio por trade > 0 con p ≤ 0,05 unilateral (bootstrap por conglomerados de día, 5000).
Informativo (no decide): por semestre, por moneda, y d3-H4 (que no pasó el holdout de E30).
Si pasa: el libro wick5m_cascada del sandbox amplía su universo a 20 monedas (migración nueva, gate). Si no pasa: queda en 5
y se registra como no generalizable.

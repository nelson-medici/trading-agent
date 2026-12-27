# Reloj adelantado y vela cerrada (2026-12-27, W52)
**Defecto:** `sandbox/book.py`, `sandbox/discretionary.py` y `research/event_scanner.py` deciden con la hora local si una vela
cerró. El reloj de la notebook adelanta ~3,8 s/día (14,9 s el 26/12, máximo 15,1 s). Con más de 30 s (40/45 s según el
job), una vela en curso contaría como cerrada: look-ahead en los libros virtuales y en la sombra E31.
**Cambio:** `jobs.market_now()` descuenta el adelanto medido contra Binance (`clock_offset_ms`) y los tres jobs lo pasan
como `now`. Si el reloj atrasa o no hay medición, queda la hora local (nunca adelanta el cierre). Una vela salteada se
recupera en el ciclo siguiente.
**Medición fallida:** `record_clock_offset` conserva la última medición buena (ccxt deja 0 si no logra sincronizar).
**Rebote (`capitulation_bounce`, con capital simulado):** corre cada 2 min y mira velas de 1 h, así que cualquier adelanto
podía incluir los últimos segundos de una hora en curso y dejarla una hora en caché. También usa `market_now()`.
**Límites:** entre el arranque y la primera ingesta no hay medición y se usa la hora local; una vela parcial tomada en esa
ventana con más de 30 s de adelanto no se corrige sola. El desfase incluye la latencia de red (conservador).
**Re-baseline:** libros y E31: no corresponde, con desfase medido < 30 s el conjunto de velas cerradas es idéntico (test
parametrizado). Rebote: puede diferir solo en disparos vistos segundos antes del cierre de la hora; no hay trades nuevos
del rebote desde el 03/12, así que no hay serie que separar.
**Además (RADAR-404):** `adaptive_monitor` deja de consultar `scalper_radar`, tabla que nunca existió (~3.500 pedidos 404
por día). La rama nunca se activó, así que el comportamiento no cambia.
**Rollback:** revertir el commit. Efecto: al próximo reinicio del motor.

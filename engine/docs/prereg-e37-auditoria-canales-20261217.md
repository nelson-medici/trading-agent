# E37 · Prerregistro · Auditoría PROSPECTIVA de canales públicos de señales cripto · 2026-12-17 14:30 UTC
Pedido de Nelson (17/12): seguir canales públicos de señales en lugar de reglas sacadas del historial. Acordado: no copiar
a ciegas; medir hacia adelante. Escrito ANTES de registrar la primera señal. Complementa E36 (historiales de canales
mayormente no verificables, `knowledge/claude/resultados-e36-*`); acá no se usa NINGÚN historial de canal como evidencia.

## Hipótesis
H1: al menos un canal público popular publica señales con expectancia neta positiva para quien las sigue al pie de la
letra, después de comisiones, slippage y funding, y mejor que entrar al azar con los mismos niveles relativos.
H0 (lo que esperamos refutar o no): EV neto ≤ 0 o exceso sobre el azar ≤ 0.

## Canales (fijados hoy, por suscriptores y porque su vista web t.me/s/ publica setups sin login)
Binance Killers (@binancekillers, 218K, setups condicionales "VIP market update"), Wall Street Queen
(@wallstreetqueenofficial, 137K), Wolf of Trading (@wolfoftrading, 111K), Crypto Classics (@CryptoClassics, 109K, solo
anuncios de resultados: se registra para contar anuncios sin señal previa), Coin Signals (@coin_signals, 70,7K),
MYC Signals (@mycryptopedia, 13,9K, formato Cornix). Lista en `research/e37/channels.json`.
Descartados hoy: Fat Pig, Crypto Inner Circle, Universal, Learn2Trade, AltSignals, Fed. Russian Insiders y Bitcoin
Bullets (sin setups públicos en las últimas semanas); VerifiedCrypto, Evening Trader y otros (sin vista pública).
Observación previa (descriptiva, no evidencia): en las últimas ~160 publicaciones de cada uno, la mayoría de los canales
grandes publica RESULTADOS de su grupo VIP, no la señal antes de tiempo.

## Registro (prueba de anterioridad)
GitHub Actions (`.github/workflows/e37-signals.yml`) lee cada canal cada 10 min y agrega a la rama `e37-data`
(`e37/messages.jsonl`, `signals.jsonl`, `resolutions.jsonl`, `runs.jsonl`): eventos new / edit / gone con texto,
sha256, hora de publicación (Telegram) y hora de captura. Cada línea encadena el hash de la anterior (`ledger.verify`)
y cada commit queda fechado en GitHub. Nada se reescribe.
Señal PROSPECTIVA = publicada desde 2026-12-17 15:00 UTC, primera versión (las ediciones se cuentan aparte; si ya
figuraba como editada en la primera captura, queda fuera) y capturada ≤ 2 h después de publicarse. Lo capturado en la primera lectura (backfill) no cuenta. Se reportan mensajes editados,
borrados (y cuántos eran señales) y demora de captura.

## Extracción (código, `research/e37/signals.py`, versión e37-p1)
Fija: símbolo, lado, zona de entrada, objetivos (máx. 6), stop. Condicional (Binance Killers): "Hold X and reclaim R and
this pushes toward T. A <4h/daily/weekly> close below I would invalidate this" → gatillo R, objetivo T, invalidación I
por cierre en esa temporalidad; si el gatillo dice "a 4h close above R", el gatillo es por cierre de esa temporalidad
(si no, cierre 1h); si no hay verbo de gatillo (solo "Hold X"), entrada inmediata. Lado = signo de T − R.
Dominancia, ETH/BTC, DXY y niveles en % = no operables (se cuentan). "SIGNAL ID … [VIP ONLY]" = señal oculta (se cuenta)
y los anuncios "Target ✅ / % profit" = anuncio de resultado (se cuenta; permite contrastar lo que el canal dice que ganó). Lo que no se pueda extraer sin ambigüedad = "sin
parsear" (se cuenta y se revisa a mano en el reporte; no se re-interpreta a favor del canal).

## Simulación (código, `research/e37/sim.py`, versión e37-s1; velas 1m Binance USDT-M, si no hay, spot)
- Inicio: minuto siguiente a la hora de publicación (lo que vería un seguidor).
- Fija: si el precio ya está en la zona (o mejor) → mercado (taker + slippage); si está fuera → límite en el borde de la
  zona, vigente 24 h, llena solo si el precio la atraviesa 0,1 % (maker). Si toca el objetivo 1 sin llenar, o el precio ya
  pasó el stop → "no llenada" (se reporta la tasa de llenado).
- Condicional: gatillo por cierre (1h o la temporalidad que diga el canal) más allá de R dentro de 7 días; se cancela si
  antes un cierre de la vela del gatillo (1h o la que diga el canal) pasa I, o el precio toca T. Entrada a mercado en la apertura siguiente.
- Salidas: objetivo = límite maker; stop = taker + slippage (fijas: al tocar; condicionales: al cierre de la temporalidad
  que dice el canal, UTC, semana desde el lunes). Si en la misma vela se tocan objetivo y stop, cuenta stop. Cierre forzado
  a los 14 días. Sin stop publicado: solo objetivo u horizonte (marcado).
- Políticas: P1 = todo sale en TP1; P2 = partes iguales en cada objetivo con el stop original (copiar literal);
  C = condicional (un objetivo).
- Costos: taker 0,05 %, maker 0,02 %, slippage 0,02 % BTC/ETH y 0,05 % resto, funding 0,01 % cada 8 h siempre en contra.
  Retorno sin apalancamiento (el apalancamiento que anuncia el canal multiplica igual ganancias y pérdidas; se reporta aparte).

## Línea de base
Por señal llenada, 20 entradas a mercado en minutos al azar (semilla = hash de la señal) entre 21 y 7 días antes de la
publicación, misma moneda, mismo lado, mismos niveles relativos, mismas reglas de salida (con datos completos hasta su
horizonte: la resolución espera esa ventana) y el mismo tipo de costo de entrada (maker si la señal llenó con límite).
Exceso = retorno − media azar. Un hueco de velas > 6 h durante una posición la invalida ("data_gap", se reporta).

## Métricas, duración y aceptación
Por canal y política: n, llenado, acierto TP1 (IC Wilson 95 %), EV neto %/trade, PF, drawdown máximo (suma de retornos en
orden de cierre), EV azar, exceso, p bootstrap unilateral (10.000) de EV > 0 y de exceso > 0.
Lecturas semanales DESCRIPTIVAS. Cierre de registro: 2027-01-31; evaluación final: 2027-02-16 (tras el horizonte).
Un canal-política PASA si n ≥ 30, EV > 0, PF > 1,10, exceso > 0, y ambos p pasan Benjamini-Hochberg q 0,10 sobre todas
las pruebas con n ≥ 30. n < 30 = inconcluso (no se afirma nada). Si un canal pasa: seguir sus señales en el sandbox de
perps (capital virtual) vía compuerta y otro período prospectivo; nada al portafolio operativo.

## Riesgos conocidos
Borrados entre publicación y captura (≤ 10-20 min) favorecen al canal; se reportan los borrados detectados. Mensajes
viejos que salen de la primera página no se re-chequean. GitHub puede atrasar el cron. Muestra chica en canales con
pocas señales públicas: se espera n ≥ 30 solo en Binance Killers.

## Cambios posteriores
Ningún criterio, ventana (2 h), costo ni regla de simulación cambia. Las filas ya registradas no se tocan ni se re-interpretan.
- 2026-12-28 · Recolección: GitHub ejecutó el cron de 10 min cada ~4 h (62 corridas en 11 días, hueco mediano 4,1 h, máximo 7,7 h),
  así que 21 de 32 señales extraídas de Binance Killers se capturaron después de las 2 h y quedan excluidas para siempre. Desde ahora cada
  corrida programada sigue recolectando cada 10 min durante 4 h (`research/e37/loop.sh`). La pérdida depende del horario de
  GitHub, no del resultado de la señal. La resolución diaria también corre si el reporte tiene más de 20 h.
- 2026-12-28 · Parser `e37-p2` (solo mensajes nuevos): los setups con niveles que no se pueden extraer pasan de "no señal" a
  "sin parsear", y los índices $ALTCOINS / $CRYPTOMCAP pasan a "no operables". No agrega señales operables a ningún canal.

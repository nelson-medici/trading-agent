# Preregistro E19 · "Menos trades, más grandes" (cascada 4H→1H→15M, checklist 8 puntos, tendencia 4H)

Escrito 2026-12-09 ~01:00 UTC, ANTES de descargar o mirar datos para esta familia. Código: `research/e19/e19.js`
(navegador sobre data-api.binance.vision, mismo patrón que E14/E18).

## Motivación (postmortem del scalper, consulta SQL 2026-12-09 sobre `scalper_trades`)
81 trades cerrados, 8 ganadores (9,9 %), P&L −18,98 USD, comisiones 9,54 USD, P&L bruto (sin comisión) −9,44 USD.
Riesgo medio 0,48 % del precio y objetivo medio 0,96 %; costo ida+vuelta ≈ 0,20 % = 42 % del riesgo por trade.
Salidas: 34 stop (−12,69), 32 time_stop (−5,67), 8 target (+1,01), 7 session_end (−1,62).
Lectura: las señales 1m no tienen borde bruto y el costo se come casi la mitad de cada riesgo. Hipótesis de familia:
con movimientos 3–10 veces más grandes por trade (15m/1h/4h), el costo pasa a ser < 15 % del riesgo y alguna regla
de tendencia/pullback obtiene EV neto positivo.

## Datos y particiones
- Binance spot, velas 15m y 1h (4h agregado desde 1h, solo velas cerradas). Universo fijo: BTC, ETH, SOL, XRP, BNB,
  DOGE, ADA, LINK, AVAX, LTC (USDT).
- Ventana 2021-01-01 → 2026-12-08 (primeros 60 días de cada serie solo calientan indicadores).
- **Desarrollo:** entradas 2021-03-01 → 2024-06-30. **Holdout sellado:** entradas 2024-07-01 → 2026-12-08.
  El código no calcula métricas de holdout salvo `E.unseal()`, que registra fecha/hora y candidatos.
- Costo: 0,25 % ida+vuelta por trade (taker 0,10 % ×2 + 0,05 % de deslizamiento). Sensibilidad informativa 0,15 %.

## Simulación (común)
Entrada a la apertura de la vela siguiente a la señal. Stop/objetivo por toque de mínimo/máximo; si stop y objetivo
caen en la misma vela, cuenta el stop. Sin superposición: una posición por símbolo y candidato. Retorno neto por trade
= lado·(salida/entrada − 1) − costo. Riesgo inicial filtrado a [0,6 %, 4 %] del precio (fuera de eso no se opera:
garantiza costo ≤ 42 % del riesgo en el peor caso y típicamente < 15 %).

## Candidatos (lista cerrada, 9 pruebas)
- **A-L2 / A-L3 (cascada long, H-TLA3).** 4H: EMA20 > EMA50 y cierre > EMA50. 1H: en las últimas 3 velas el mínimo tocó
  la EMA20 1h y el cierre 1h sigue > EMA50 1h. 15M: cierre cruza arriba de la EMA10 y RSI14 cruza arriba de 50 en la
  misma vela. Stop = mínimo de las últimas 8 velas 15m. Objetivo 2R (A-L2) o 3R (A-L3). Tope 48 h.
- **A-S2 / A-S3:** espejo short (4H EMA20 < EMA50, cierre < EMA50; 1H máximo tocó EMA20, cierre < EMA50; 15M cruce abajo
  de EMA10 y RSI abajo de 50). Stop = máximo de 8 velas.
- **B8 / B6 (checklist long tras caída, H-TLA1)**, en 1h: (1) RSI14 4h < 35 en alguna de las últimas 6 velas 4h;
  (2) divergencia alcista RSI 1h: mínimo de las últimas 12 velas < mínimo de las 12 anteriores y RSI en ese mínimo >
  RSI en el anterior; (3) mínimo de las últimas 12 velas a ≤ 1,5 % del mínimo de 14 días; (4) en las últimas 12 velas
  hubo un cierre < EMA10 − 1·ATR14; (5) GATILLO: EMA10 cruza arriba de EMA20 en 1h; (6) volumen de la vela > media 20;
  (7) ADX14 1h > 25; (8) MACD(12,26,9) > señal. B8 = las 8; B6 = gatillo (5) + al menos 5 de las otras 7.
  Stop = mínimo de 24 velas 1h; objetivo 2R; tope 72 h.
- **C1 (control: la señal momentum del scalper llevada a 15m):** cierre 15m > máximo de las 10 velas previas y volumen
  ≥ 1,5× media 20; stop = mínimo de 10 velas; objetivo 2R; tope 24 h.
- **C2-L / C2-S (tendencia 4H, Donchian):** cierre 4h > máximo de 20 velas 4h previas y cierre > EMA200 4h (short: espejo
  con mínimo y < EMA200). Stop inicial 2·ATR14 4h; trailing = máximo cierre desde entrada − 3·ATR (short espejo),
  tocado por mínimo/máximo; sin objetivo; tope 30 días.

## Métricas y criterio
Por candidato: n, % ganadores (IC Wilson 95 %), ganancia media / pérdida media, EV neto por trade, profit factor, peor
racha, máx drawdown de la curva de trades (tamaño fijo), p unilateral de EV ≤ 0 por bootstrap de días (2000 réplicas).
- **Desarrollo:** pasa si n ≥ 30, EV neto > 0, PF > 1,1 y p sobrevive Benjamini-Hochberg q = 0,05 sobre las 9 pruebas.
- **Holdout (una sola evaluación):** hasta 3 candidatos que pasen desarrollo (los de mayor EV). Pasa si n ≥ 20,
  EV neto > 0, PF > 1,1 y p < 0,05/k (Bonferroni sobre k evaluados).
- Si nada pasa desarrollo, el holdout NO se abre y la familia queda refutada en esta forma.
- Pasar holdout → integración al motor por la compuerta como estrategia en papel con validación prospectiva; nunca dinero real.
- Prohibido: cambiar parámetros tras mirar resultados y reevaluar en el mismo holdout (queda invalidado para la familia).

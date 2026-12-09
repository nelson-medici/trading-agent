# Preregistro E20 · Momentum transversal semanal entre monedas (holding rotativo)

Escrito 2026-12-09 ~01:20 UTC, antes de calcular nada de esta familia. Código: `research/e20/e20.js` (navegador),
reutiliza las velas 1h ya bajadas para E19/E19b (20 monedas).
Literatura previa: Liu, Tsyvinski y Wu (2022, J. Finance) reportan momentum de 1–4 semanas en cripto.

## Diseño
- Universo (20): BTC ETH SOL XRP BNB DOGE ADA LINK AVAX LTC DOT ATOM NEAR TRX UNI FIL ETC BCH XLM ALGO.
  Sesgo de supervivencia conocido: son monedas que hoy siguen listadas (no incluye LUNA, FTT): sesga a favor.
- Cierres diarios UTC desde 1h. Rebalanceo cada lunes 00:00 UTC con precios de cierre del domingo; se mantiene 7 días.
- Señal: retorno de los últimos L días. Se compran las K=3 de mayor retorno, pesos iguales, long-only spot.
- Costo: 0,125 % por lado sobre la fracción del portafolio que cambia (equivale a 0,25 % ida+vuelta por posición rotada).
- Filtro de régimen (variantes F): si BTC cierra el domingo bajo su SMA200 diaria, la semana queda en USDT (retorno 0).
- Candidatos (4): M7 (L=7), M28 (L=28), M7F, M28F.
- Benchmark informativo: canasta igual ponderada de las 20 (rebalanceo semanal, mismo costo de rebalanceo ≈ 0).

## Particiones
- Desarrollo: semanas que empiezan 2021-03-01 → 2024-06-30. Holdout: 2024-07-01 → 2026-12-07.
- Advertencia de contaminación: el holdout 2024-07→2026-12 ya se abrió para C2-L (tendencia 4H, otra familia) y se vio
  su EV por año. Se declara; el holdout de E20 sigue sin mirarse para estas reglas.

## Métricas y criterio
Por candidato: semanas, retorno semanal neto medio, % semanas positivas, Sharpe anualizado, máx drawdown compuesto,
retorno compuesto, exceso medio sobre el benchmark; p unilateral (media semanal ≤ 0) por bootstrap de semanas en
bloques de 4 (2000 réplicas).
- Desarrollo: pasa si media > 0, p sobrevive BH q=0,05 sobre 4, y máx DD < 60 %.
- Holdout (una vez, hasta 2 candidatos): media > 0 y p < 0,05/k, máx DD < 60 %.
- Pasa → integración por la compuerta como sombra prospectiva semanal (sin capital) y, con 12 semanas prospectivas
  positivas, propuesta de vertical Core/Tactical en papel.

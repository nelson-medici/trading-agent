# Preregistro — Experimento 2: Catálogo de eventos condicionales (protocolo v2)

**Sellado:** 2026-12-04, después de conocer el resultado del Exp. 1 (refutado para la familia de 18
features) y **antes** de ejecutar este. Misma tripleta: triple-barrier R = 1, k = 1,5σ₂₀, H = 7 barras
diarias, timeout = error, costo 0,20 % round-trip, Wilson 95 %.

## Hipótesis
H2: condicionar la emisión a eventos definidos ex ante (capitulación, día anormal, rachas, cruces,
sobrecompra) eleva la precisión triple-barrier por encima de la tasa base incondicional, y para al menos
un evento alcanza ≥ 0,90 con cobertura ≥ 0,5 % de las barras (≈ 2 señales/año/activo).

## Eventos y lados (12 pruebas; Bonferroni ×12)
E1 z₁ ≤ −2,5 (long) · E2 z₁ ≥ +2,5 (long y short) · E3 mínimo de 30 d ayer + vela verde hoy (long) ·
E4 racha roja ≥ 5 (long) · E5 racha verde ≥ 5 (short) · E6 drawdown desde ATH ≤ −50 % y RSI14 < 30 (long) ·
E7 cruce sobre EMA50 tras ≥ 20 d debajo (long) · E8 RSI14 > 80 (short y long) ·
E9 z₁ ≤ −2,5 con drawdown 90 d ≤ −25 % (long).

## Criterios
- **Significativo:** cota inferior de Wilson > tasa base del lado y p (binomial, una cola) × 12 < 0,05.
- **Soportada:** algún evento significativo con precisión ≥ 0,90 y cobertura ≥ 0,5 %.
- **Parcial:** eventos significativos con precisión 0,60–0,90 → se convierten en features/condiciones
  para empinar la curva de selectividad (P@2 %).
- **Refutada:** ningún evento significativo tras Bonferroni.

Universo: cripto-1d (BTC, ETH, SOL, XRP, DOGE, BNB) y equities-1d (SPY, QQQ, AAPL, NVDA, TSLA).
Desarrollo < 2025-07-01; holdout sellado 2025-07-01 → 2026-12-03, una sola evaluación.

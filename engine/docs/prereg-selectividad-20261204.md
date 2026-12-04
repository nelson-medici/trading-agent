# Preregistro — Experimento 1: Curva de selectividad (protocolo v2)

**Fecha de sellado:** 2026-12-04 · **Autor:** Quant Agent · **Estado:** sellado antes de ejecutar

## Hipótesis

H1 (selectividad): la precisión incondicional de ~55 % que reporta la literatura a horizonte diario
esconde un subconjunto de barras, identificable *ex ante* por un modelo de probabilidad, en el que la
precisión triple-barrier con R = 1 es ≥ 90 % con cobertura económicamente relevante (≥ 2 % de las
barras). Si existe, la meta del 90 % es un problema de **selección de cuándo emitir**, no de
predicción por vela.

H0: la precisión al subir el umbral de probabilidad no supera 75 % antes de que la cobertura caiga
por debajo del 2 %, en ningún horizonte ni grupo de activos.

## Definiciones (inmutables)

- **Predicción:** al cierre de la barra *t* se emite LONG si p̂(+1) ≥ τ, SHORT si p̂(−1) ≥ τ, nada en
  otro caso. Barreras fijadas en *t*: TP = SL = k·σ₂₀ (σ₂₀ = desvío de log-retornos de 20 barras),
  k = 1,5; vencimiento = H barras.
- **Acierto:** el precio toca TP antes que SL dentro de H barras. **Error:** toca SL primero **o vence
  sin tocar ninguna** (el timeout cuenta como error; definición conservadora).
- **Cobertura:** fracción de barras evaluables con emisión (long o short).
- **Rentabilidad neta por operación:** retorno a la salida − 0,20 % (round-trip, Binance 0,1 % por lado).
- **Métrica primaria:** precisión con intervalo de Wilson 95 %, por τ, junto con cobertura, n y EV neto.
- **Métricas secundarias:** AUC del modelo; precisión del predictor *naive* (signo de la última barra)
  al mismo τ-equivalente; tasa base de la etiqueta +1 (cobertura 100 %).

## Universo y horizontes

| Grupo | Activos | Barras | H (barras) |
|---|---|---|---|
| cripto-1d | BTC, ETH, SOL, XRP, DOGE, BNB | diario | 3, 7, 14 |
| equities-1d | SPY, QQQ, AAPL, NVDA, TSLA | diario | 3, 7, 14 |
| btc-1h | BTC | 1 h (2024-12 → 2026-12) | 4, 12, 24 |

## Features (fijas, declaradas; sin búsqueda)

Las 18 de `scripts/study_pivots.py::features()` (drawdown ATH/90d, retornos 7/30/90, RSI14, ratios de
volatilidad y volumen, distancia a EMA50/200, rachas, rango, nuevos máximos/mínimos). Sin tsfresh en
este experimento: primero la curva con features conocidas, después se mide el aporte incremental.

## Modelo y validación

- `HistGradientBoostingClassifier(max_depth=3, lr=0.05, iter=200, l2=2, min_leaf=40)`, un modelo por
  clase (+1 vs resto, −1 vs resto). Sin ajuste de hiperparámetros.
- Walk-forward anual: entrena con años < Y, evalúa Y; Y ∈ [2019, 2025-06-30] (desarrollo).
- Purged walk-forward CV (embargo 2 %) como control de fuga temporal; se reporta al lado.
- **Holdout sellado:** 2025-07-01 → 2026-12-03. Se evalúa **una sola vez**, con la configuración
  exacta de este documento, mediante `--holdout`; el acceso queda escrito en `data/trial_registry.jsonl`.
  Si se modifica algo después de verlo, este holdout queda quemado para esta familia.

## Ensayos declarados

3 grupos × 3 horizontes × 2 lados = 18 curvas. Ningún otro parámetro se explora. Todo ensayo
(incluida la corrida con oráculo con fuga) se anota automáticamente en `trial_registry.jsonl`.

## Control del instrumento

Antes del resultado real se corre `--leak-check`: se inyecta una feature con el retorno futuro. El
pipeline debe **rechazar** ese resultado por la regla de alarma (precisión > 0,75 a cobertura > 50 %, o
naive ≈ modelo). Si no lo rechaza, el instrumento está roto y el experimento no vale.

## Criterios de aceptación / rechazo (sobre desarrollo, luego confirmación en holdout)

- **Soportada:** existe τ con precisión ≥ 0,90, cota inferior de Wilson ≥ 0,80, cobertura ≥ 2 %,
  n ≥ 100 y EV neto > 0, en ≥ 2 de los 3 horizontes de un grupo.
- **Parcial:** precisión máxima 0,75–0,90 a cobertura ≥ 2 % → la selectividad existe pero las
  features no alcanzan; siguiente paso es aporte incremental de features (tsfresh, imbalance, régimen).
- **Refutada (para esta familia):** precisión máxima < 0,75 a cobertura ≥ 2 % en todos los grupos.

## Baselines

- Tasa base de +1 (sin modelo, cobertura 100 %).
- Naive: emitir LONG si la última barra fue alcista, SHORT si bajista.
- Literatura: 54–59 % direccional diario (Fischer & Krauss 2018; Akyildirim et al. 2021).

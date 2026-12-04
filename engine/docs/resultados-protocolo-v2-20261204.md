# Protocolo v2 — Resultados de los experimentos 1 y 2 (2026-12-04)

Contexto: tras el informe de literatura (`claude/evidencia-literatura-bots-20261204.md`), la meta del 90 %
se reespecifica como **tripleta preregistrada**: precisión triple-barrier (R ≥ 1) + cobertura mínima +
P&L neto, con Wilson 95 %. KPI de progreso: **P@2 %** (precisión a cobertura 2 %). Cambio de
instrumento: los resultados anteriores (acierto direccional de horizonte fijo) no se comparan con estos.

Evidencia: `scripts/study_selectivity.py`, `scripts/study_events.py`, `docs/prereg-*.md`,
`docs/results-*-dev-20261204.json`, `docs/trial_registry.jsonl`. Datos: Yahoo diario (11 activos) y
BTC 1h (2 años). Desarrollo < 2025-07-01. **Holdout 2025-07-01 → 2026-12-03 sellado, sin usar.**

## Control del instrumento
Oráculo con fuga (retorno futuro como feature): AUC 0,94, precisión 0,94–0,99 a cobertura 4–16 %.
La regla de alarma lo rechazó. Ahora se conoce la "forma" de una fuga en esta métrica.

## Exp. 1 — Curva de selectividad (18 features, GBDT, walk-forward)
**Refutada para esta familia.** AUC 0,50–0,59 en todos los grupos y horizontes.

| Grupo | Mejor H | P@≥2 % | Wilson lo | Cobertura | EV neto/op | Base |
|---|---|---|---|---|---|---|
| cripto-1d | 7 | 0,393 | 0,372 | 15,1 % | +0,75 % | 0,382 |
| equities-1d | 14 | 0,594 | 0,536 | 3,4 % | −0,27 % | 0,568 |
| btc-1h | 24 | 0,579 | 0,501 | 7,3 % | +0,06 % | 0,494 |

La precisión sí sube con τ (btc-1h H24: 0,48 → 0,68 a τ=0,95, n=68): la curva existe pero es plana.
A 1h la barrera 1,5σ es chica y los 20 bps vuelven negativo el EV en casi todos los τ.

## Exp. 2 — Catálogo de 9 eventos (12 pruebas, Bonferroni), H=7
**Parcial.** Cinco pruebas significativas; ninguna ≥ 0,90.

| Grupo | Evento | n | Cob. | Prec. | Wilson | EV neto | Prec. entre resueltas* |
|---|---|---|---|---|---|---|---|
| cripto | E8 RSI>80 **long** (continuación) | 457 | 2,7 % | 0,519 | [0,47–0,56] | **+3,68 %** | 0,61 |
| cripto | E2 día anormal z≥+2,5 **long** | 339 | 2,0 % | 0,499 | [0,45–0,55] | **+3,70 %** | 0,61 |
| cripto | E6 dd ATH ≤ −50 % y RSI<30 long | 538 | 3,2 % | 0,489 | [0,45–0,53] | +2,94 % | 0,64 |
| cripto | E9 z≤−2,5 y dd90 ≤ −25 % long | 120 | 0,7 % | 0,517 | [0,43–0,60] | +1,95 % | 0,59 |
| equities | E4 racha roja ≥ 5 long | 593 | 1,6 % | 0,541 | [0,50–0,58] | +1,04 % | 0,61 |

\* exploratorio, no preregistrado: target / (target + stop), excluyendo timeouts.

Todos los **shorts** (reversión contra fuerza: RSI>80 short, racha verde short, día anormal short)
perdieron (precisión 0,30–0,35, EV −1 a −4 %). En cripto diario **la continuación le gana a la
reversión**, coherente con TSMOM de la literatura y con la pérdida de hoy del scoring (compró reversión).

## Conocimiento
- Validado (desarrollo): con información de precio/volumen diario, la precisión direccional R=1
  condicionada tope en ~0,52 (0,60–0,64 entre resueltas). El 90 % no está en estas features.
- Validado: los eventos de fuerza (día anormal alcista, RSI>80) en cripto tienen EV neto +3,7 %/op a 7 d.
  Candidatos a challenger de Core/Tactical, pendiente holdout y evidencia prospectiva.
- Refutado: short por sobrecompra/racha en cripto diario.

## Decisión y próximos experimentos (en orden)
1. **Exp. 3 — Información nueva, aporte incremental a P@2 %**: flujo taker 1m de Binance agregado a
   15 min → horizonte 4–12 h (hueco de la literatura; datos en data.binance.vision), régimen (HMM/jump
   model) y features cross-asset (BTC→alts). Se mide ΔP@2 % contra el baseline de arriba; FDR.
2. **Exp. 4 — Stacking de eventos + abstención**: los eventos significativos como features de un
   segundo modelo que decide *si emitir*; objetivo empinar la curva, no mover la base.
3. **Challenger Core**: E2/E8 long con TSMOM (lookback 10–28 d) y filtro de régimen, en shadow
   prospectivo con la tripleta registrada en `predictions`.
4. Holdout: se abre **una sola vez** cuando Exp. 3 y 4 tengan configuración cerrada.

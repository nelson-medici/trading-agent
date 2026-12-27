# E39 · Resultados (2026-12-27) · prereg: prereg-e39-regimen-control-volatilidad-20261227.md (commit 5afe162)
Código: `research/e39/` (e39.py sobre el simulador de E33 con la corrección de abajo). Datos: 7.087 archivos de Binance
(S3), 0 fallidos, sin huecos. Reproduce E33 en desarrollo (S3a ≈ 9.537 y S5d 862,6 contra 9.537,5 y 862,6; S3a varía
≤ 0,1 % entre corridas por el orden de recorrido de las posiciones).

## Conclusión
- **E39-B (rotación BTC/ETH/efectivo con control de volatilidad) PASA el holdout, por margen mínimo** (p 0,047 contra 0,05).
- **E39-A (momentum top-5 con filtro BTC y control de volatilidad) REFUTADA** en holdout (p 0,128).
- E39-B no demuestra superar al Champion S5b: exceso +0,90 pb/día, IC95 [−5,9; +8,0], p 0,40. Es evidencia moderada.

## Números (netos, USD 100 iniciales)
| Período | Id | CAGR | Sharpe | DD | n | acierto | EV USD/op | PF | días con P&L o costo | media pb/día [IC95] | p | ¿pasa? |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Desarrollo | BTC | 51,0 % | 0,95 | −76,6 % | 1 | | | | 100 % | 18,41 | | baseline |
| Desarrollo | S5b | 61,0 % | 1,22 | −38,7 % | 24 | 33,3 % | 17,88 | 2,64 | 58,9 % | 16,27 [1,1; 32,0] | 0,022 | Champion |
| Desarrollo | E39-A | 75,4 % | 1,64 | −29,1 % | 191 | 55,5 % | 3,22 | 2,37 | 56,8 % | 17,41 [6,7; 29,1] | 0,004 | sí |
| Desarrollo | E39-B | 57,0 % | 1,48 | −37,9 % | 27 | 55,6 % | 14,24 | 2,62 | 54,6 % | 13,99 [3,8; 24,8] | 0,005 | sí |
| Holdout | BTC | 12,3 % | 0,48 | −65,5 % | 1 | | | | 100 % | 6,21 | | baseline |
| Holdout | S5b | 26,0 % | 0,87 | −36,5 % | 23 | 17,4 % | 5,33 | 2,25 | 58,9 % | 7,81 [−1,6; 18,3] | 0,067 | Champion |
| Holdout | E39-A | 20,5 % | 0,73 | −39,2 % | 225 | 39,1 % | 0,40 | 1,41 | 58,5 % | 6,56 [−3,5; 18,5] | 0,128 | NO |
| Holdout | E39-B | 31,5 % | 1,07 | −38,8 % | 31 | 51,6 % (IC95 34,8–68,0) | 5,10 | 2,22 | 52,7 % | 8,71 [−0,9; 18,9] | 0,047 | sí |

## Error de medición encontrado (afecta a E33)
El simulador de E33 dejaba los costos de rebalanceo fuera de la serie diaria: capital, EV y PF eran netos, pero p, Sharpe,
DD e IC eran BRUTOS. El prereg pide retorno neto. La primera corrida de E39 usó esa serie (E39-B p 0,040, DD −38,3 %;
E39-A p 0,107, DD −38,1 %) y mostró el defecto porque duplicar la comisión no movía p. Se corrigió la medición (una
línea, `bt_neto.py`), sin tocar reglas, y se recalculó todo E33. **Ningún veredicto de E33 cambia:**
S5b holdout p 0,057 → 0,067 (exigía < 0,10), Sharpe 0,92 → 0,87, DD −35 → −36,5 %; S4 p 0,0006; S3b p 0,62, refutada.
En desarrollo S5b, S3b y S4 siguen pasando; S1b p 0,037 y S1a p 0,055, ambas afuera por DD como antes.

## Intentos de refutar E39-B
- Azar del bootstrap (`seeds.py`, 8 semillas × 5.000 réplicas): p entre 0,040 y 0,049, media 0,044. No es robusto a otras
  decisiones de cálculo: con menos réplicas (2.000) algunas semillas dan 0,052, y con bloques de 20–30 días da 0,053–0,055.
- Ejecución un día tarde: PF 2,30, V 279 (no depende de operar justo al cierre). Con comisión doble PF 2,12 y V 246, pero
  **p 0,052: no pasaría**.
- Por año (neto): 2023 +36,0 %, 2024 +18,8 % (S5b +64,4 %), 2025 +29,9 %, 2026 +22,9 %. Sin su mejor tramo conserva la mitad del log-retorno.
- Explicación alternativa vigente: buena parte es el filtro de tendencia, ya visto en este período (correlación 0,77 con S5b).
- Múltiples pruebas: sobre este holdout ya se abrieron 5 candidatos (3 de E33 y 2 de E39). Con Bonferroni por 5
  (0,10/5 = 0,02) NO pasaría. El criterio preregistrado era por 2.

## Decisión
1. No va a capital operativo ni reemplaza a S5b. Cumple el criterio del prereg para un libro en sandbox (Sharpe 1,07
   contra 0,87), pero se elige el seguimiento prospectivo del punto 2: mide lo mismo sin depender de la notebook.
   Exposición real: 51,7 % de los días en holdout.
2. Seguimiento prospectivo con regla congelada desde el lunes 2026-12-28: `research/e39/prospectivo.py`, corrido por la
   sesión semanal en la nube (no depende de que la notebook esté encendida). Informa E39-B, S5b y BTC juntos.
3. Evaluación única: 2027-12-27 o 10 operaciones cerradas, lo primero. Pasa si EV neto > 0, PF > 1, DD > −40 % y capital
   final ≥ S5b en la misma ventana. Hasta entonces es descriptivo. n será chico: un pase no será prueba concluyente.
4. Estado hoy (cierre 26/12): efectivo. BTC 49.346 contra SMA100 69.097; ETH 1.580 contra 2.076.
5. Familia cerrada en este holdout: no se prueban otros niveles de volatilidad, ventanas ni top-N.

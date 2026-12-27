# E39 · Regímenes E33 con control de volatilidad (prerregistro)
Fecha: 2026-12-27, escrito y commiteado ANTES de escribir el código y de bajar los datos. Semanal W52.

## Por qué
En E33 el único borde validado fue estar en efectivo cuando BTC cae bajo su SMA100 (S5b). Dos candidatos con más
retorno en desarrollo quedaron afuera SOLO por drawdown y su holdout nunca se abrió: S3a (momentum top-5 con filtro BTC,
DD −49,8 %) y S5d (rotación BTC/ETH/efectivo, DD −62,6 %). A diferencia de S1/S2, ninguno de los dos tenía control de
volatilidad. Hipótesis: con la misma señal y exposición reducida cuando la volatilidad es alta, el DD baja de 40 % sin
perder el borde. Es el paso siguiente de la línea E33 del BACKLOG. E33-S4-SB (carry) se posterga: rinde 2,2 %/año
(≈ USD 2 por cada 100), menos valor informativo que esto.

## Candidatos (lista cerrada, 2; parámetros copiados de E33, ninguno se ajusta)
- E39-A = S3a: lunes, si BTC > SMA100, top-5 por retorno 28 d del universo de 24, pesos iguales; si no, efectivo.
- E39-B = S5d: lunes, BTC o ETH, el de mayor retorno 30 d si es > 0 y su cierre > su SMA100; si no, efectivo.
- Control de volatilidad: todos los pesos × min(1, 0,40 / σ), σ = volatilidad anualizada realizada de esa canasta en
  los 60 días hasta t (misma convención y mismo 40 % que S1a). Sin apalancamiento. Se recalcula solo los lunes.

## Datos, costos, partición, simulación
Idénticos a E33 (prereg-e33 y research/e33/bt.py): mismas 24 monedas fijas ex-ante, spot 1d, 0,10 % + 0,02/0,05 % por
lado, USD 100, orden mínima USD 5, señal y ejecución al cierre t, retorno desde t+1.
Desarrollo 2020-01-01→2023-06-30. Holdout 2023-07-01→2026-12-14, una sola evaluación por candidato.

## Definiciones
Unidad de operación: posición por activo de apertura a cierre. Acierto: P&L neto > 0. Cobertura: fracción de días con
exposición. Primaria: retorno diario neto medio > 0, p unilateral por bootstrap estacionario (bloque 10, 5000 réplicas).
Baselines: BTC comprar y mantener, y S5b (Champion) en la misma ventana.

## Criterios
- Control de reproducción: sin control de volatilidad, el código debe reproducir los números de E33 en desarrollo.
- Pasa desarrollo: EV neto > 0, PF > 1, DD > −40 %, p dentro de BH q 0,10 (m = 2).
- Pasa holdout: EV neto > 0, PF > 1, DD > −40 %, p < 0,05 (0,10 con Bonferroni por 2), n ≥ 20 operaciones.
- Para proponer libro en sandbox además: Sharpe mayor que S5b en la misma ventana, o correlación diaria con S5b < 0,5.
  Si pasa el holdout pero no esto, no aporta sobre el Champion y no se implementa.
- Si falla: familia cerrada; no se prueban otros niveles de volatilidad, ventanas ni top-N sobre este holdout.

## Límites declarados
- El desarrollo NO es evidencia independiente: los candidatos se eligieron mirando su resultado de E33. Decide el holdout.
- El período del holdout ya fue visto por S5b, S3b y S4: se sabe que el filtro BTC > SMA100 funcionó ahí, así que un pase
  puede deberse solo al filtro. Por eso se exige aporte sobre S5b.
- Prior en contra de E39-A: el mismo ranking de 28 d en versión neutral (S3b) falló este holdout (PF 0,93), y E20 falló.
- Universo de 2019; una moneda deslistada sale al último cierre (optimista).

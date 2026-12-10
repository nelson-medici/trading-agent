# Preregistro E27b · confirmatoria en holdout: régimen top-down + retroceso 1h (2026-12-10, commit adea013 04:37 UTC; descarga del holdout iniciada 04:37:33 UTC)

Registrado ANTES de descargar velas posteriores a 2024-12-31. E27 quedó REFUTADO por su criterio (0/290 BH); esto es un
experimento nuevo, declarado como tal: una sola hipótesis elegida en desarrollo, probada una vez en datos nunca vistos.
El holdout 2025-01-01 → 2026-12-08 no fue descargado ni mirado por ninguna corrida de E27.

## Hipótesis primaria (única que decide)
H27b: la regla 1h-R1-P2-a2-b3 de E27 (régimen diario SMA200 + 4h EMA50; gatillo cierre 1h a 2·ATR14 de la EMA20 contra
el lado; límite 3 velas; TP 2·ATR maker; SL 3·ATR mercado; time stop 48 h; costos perps de E27), aplicada al universo
A ∪ B (20 monedas) junta, tiene EV neto > 0 en el holdout.
- Estadístico: serie diaria de retornos netos sumados (días del holdout), t-test de un lado, α = 0,05.
- Pasa si p < 0,05 Y PF > 1,05. Sin ajustes posteriores: cualquier cambio invalida el holdout para la familia 1h-R1.
## Secundarias (solo informan, no deciden): P1-a2-b3 y P3-a2-b3 de la misma familia; largos vs cortos; por año.
## Si pasa: candidata a operar en Tactical (pool operativo) tras n ≥ 30 prospectivo en sandbox con EV > 0 y PF > 1,2.
## Si no pasa: la familia queda refutada; el sandbox la sigue midiendo solo como registro prospectivo.

## Advertencias declaradas (observaciones del validador, antes de abrir el holdout)
- La cláusula "si no pasa" de E27 decía que el próximo paso sería información nueva y no otra grilla de precio. E27b va
  contra el espíritu de esa cláusula y consume el holdout sellado. Se hace igual porque es UNA hipótesis fija (no una
  grilla) y porque es la única pista con EV > 0 en ambos años; queda declarado.
- Juntar A ∪ B es una elección posterior a ver desarrollo por universo (A: EV +0,23 %, p 0,052; B: +0,50 %, p 0,021).
  Justificación: la regla es la misma y el sandbox la corre sobre las 20 monedas; probar cada universo por separado
  duplicaría las pruebas. Se reportan A y B por separado como secundarias.
- En la enmienda v1.1, R0 para ARB/SUI debía empezar con 30 días de historia; e27.js no lo aplica (solo afecta R0, que
  dio 0/144 positivas; no cambia ninguna conclusión). La familia R1 sí exige 200 días de diario por construcción.

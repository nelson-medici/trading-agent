# E33 · Cambio de enfoque: estrategias diarias/semanales de portafolio (prerregistro)
Fecha: 2026-12-15 00:55 UTC, escrito ANTES de bajar o mirar ningún dato de esta familia.
Pedido: Nelson 15/12 ("hace 1 mes que no ganamos un centavo... cambiar el enfoque").

## Por qué esta familia es distinta de lo refutado
Todo lo refutado (E14-E32) busca predecir la próxima vela o un evento de 5m-4h, operación por operación.
E33 deja de predecir operaciones: arma PORTAFOLIOS diarios/semanales con primas de riesgo documentadas
(tendencia de series temporales, carry de funding, filtro de régimen). Relacionados y ya refutados: E19b (tendencia 4H por operación,
holdout consumido para esa familia) y E20 (momentum transversal semanal top-3 sin filtro). Aquí no se reabren con otros parámetros:
S3 agrega filtro de mercado y pata corta; se reporta igual con esa advertencia.

## Datos
Binance data.binance.vision (bucket S3, accesible desde la nube vía s3-ap-northeast-1.amazonaws.com).
Spot 1d USDT y UM perps 1d + fundingRate mensual. Historia desde 2019-08 (calentamiento 120 d).
Universo fijo ex-ante (pares USDT listados en Binance antes de 2020-01, incluye perdedores):
BTC ETH BNB XRP ADA LTC BCH EOS TRX XLM LINK ETC NEO ATOM XTZ DOGE VET ONT IOTA ZEC DASH QTUM ALGO MATIC.
Una moneda entra cuando tiene 120 d de historia; si deja de cotizar, sale al último cierre (sesgo optimista, se reporta).

## Partición
Desarrollo: 2020-01-01 → 2023-06-30. Holdout SELLADO: 2023-07-01 → 2026-12-14. Una sola evaluación de holdout por candidato.
Solo pasan a holdout los candidatos que en desarrollo cumplen TODO: BH q=0,10 sobre la p primaria, PF por operación > 1, EV neto > 0, DD máx < 40 %.

## Costos (por lado)
Spot: comisión 0,10 % + slippage 0,02 % (BTC/ETH) o 0,05 % (resto). Perps: 0,05 % + mismo slippage + funding real cobrado/pagado cada 8 h (agregado diario).
Capital USD 100, orden mínima USD 5 (MIN_NOTIONAL); un rebalanceo se hace solo si |Δ| ≥ USD 5 y ≥ 20 % del peso objetivo. Ejecución al cierre diario de la señal + slippage (sin look-ahead: señal con datos hasta el cierre t, ejecución a close t, retorno desde t+1).

## Candidatos (lista cerrada)
B0 baselines (no se testean, se comparan): BTC buy&hold; canasta equiponderada del universo rebalanceada mensual; efectivo.
S1a TSMOM largo solo, universo completo: señal = media de sign(ret 20/60/120 d); peso ∝ señal/vol30, objetivo vol cartera 40 % anual, bruto ≤ 100 %, rebalanceo semanal (lunes).
S1b igual que S1a solo BTC+ETH.
S2  TSMOM largo/corto en perps (misma señal, cortos permitidos), con funding, bruto ≤ 100 %.
S3a Momentum transversal: lunes, top-5 por retorno 28 d, solo si BTC > SMA100; si no, efectivo. Equiponderado.
S3b Momentum transversal neutral en perps: largo top-5 / corto bottom-5 (28 d), semanal.
S4  Carry spot-perp neutral: por moneda, si funding medio 3 d > 0,01 %/8h → largo spot + corto perp (mismo nocional); sale si media 3 d < 0. Capital repartido en partes iguales entre posiciones abiertas (máx 5, prioridad mayor funding).
S5a Régimen BTC: BTC si cierre > SMA50, si no efectivo. S5b SMA100. S5c SMA200.
S5d Rotación BTC/ETH/efectivo: lunes, el de mayor ret 30 d si ese ret > 0 y su cierre > SMA100; si no, efectivo.
S6  Equities (si hay fuente accesible): SPY/QQQ con filtro SMA200 y momentum dual (SPY/EFA/AGG). Si no hay datos, queda pendiente, no se inventa.

## Medidas
Primaria: retorno diario neto medio > 0, p unilateral por bootstrap estacionario en bloques (bloque medio 10 d, 5000 réplicas).
Reportar por candidato y período: CAGR, Sharpe, DD máx, n operaciones (apertura→cierre de una posición por activo), acierto, EV neto por operación, PF, IC95 bootstrap del retorno medio, exposición media, y diferencia vs BTC buy&hold y vs efectivo.
Meta temporal: EV neto > 0 y PF > 1 por estrategia. Exceso sobre deriva: para largos-solo se reporta también vs buy&hold.

## Aceptación en holdout
EV neto > 0, PF > 1, retorno medio > 0 con p < 0,10 unilateral, DD máx < 40 %. Pasa → sandbox con capital virtual vía compuerta.
Todo ensayo (también los descartados) queda en el registro de resultados.

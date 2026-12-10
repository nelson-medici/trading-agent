# Preregistro E28 (factor transversal de funding) y E29 (grilla neutral en perps) · 2026-12-10 06:04 UTC (sha256 de esta sección al cerrarla: f2e67977…)

Origen: hilo "Investigar qué hacen otros bots de trading rentables". Escrito ANTES de bajar datos.
Datos: endpoints públicos de fapi.binance.com (klines, fundingRate) desde el Chrome de Nelson (misma técnica E21).
Desarrollo 2022-07-04 → 2024-06-30. Holdout 2024-07-01 → 2026-12-07: se abre UNA vez y solo para lo que pase desarrollo.
Aviso de independencia: E28 replica un resultado publicado (Vine 2026, datos 2023-01→2026-05), así que el holdout NO es ciego a la literatura; cuenta como replicación con nuestros costos, no como descubrimiento.

## E28 · Factor transversal de funding (lo que hacen los bots/fondos de "funding arb" market-neutral)
Hipótesis: las monedas con funding alto (multitud apalancada en largo) rinden menos, neto de funding, que las de funding bajo. Quién paga: el especulador apalancado que paga funding y sobrepaga el upside.
Universo fijo (30 perps USDT): BTC ETH BNB SOL XRP DOGE ADA LINK AVAX LTC DOT TRX ATOM ETC BCH FIL NEAR UNI AAVE XLM ALGO SAND MANA AXS EOS XTZ THETA VET ICP APE. Una moneda entra cuando tiene ≥ 7 días de funding y sale si deja de cotizar.
Regla: cada lunes 00:00 UTC, señal = suma del funding de los 7 días previos. Largo tercio inferior, corto tercio superior, igual peso, bruto 1 (0,5 largo / 0,5 corto). Mantener 7 días.
Retorno: precio perp (cierre a cierre 8h) + funding real (el corto cobra funding positivo, el largo lo paga). Costo 0,07 %/lado sobre el cambio de pesos (taker 0,05 + slippage 0,02).
Una sola configuración decide (7d, terciles, semanal). Robustez informativa (no decide): señal 3d y 14d.
Criterio desarrollo: media semanal neta > 0 con p ≤ 0,05 unilateral (bootstrap por bloques de 4 semanas, 5000 réplicas).
Criterio holdout: Sharpe anualizado neto ≥ 0,5 Y p ≤ 0,05 unilateral. Baseline: 0 (es neutral); informativo: canasta comprada y mantenida.
Ejecutabilidad: con USD 100 el mínimo nocional de Binance (5 USDT la mayoría; BTC 100, ETH 20) impide 20 patas; solo podría ir al sandbox virtual.

## E29 · Grilla neutral diaria en perps (lo que venden Pionex/Bitget/3Commas/Binance "grid bot")
Hipótesis: el precio revierte a escala 0,5–2 % dentro del día lo bastante para que una grilla con órdenes maker gane neto. Bajo paseo aleatorio la teoría da EV ≈ 0 antes de costos (arXiv 2506.11921), así que el baseline es −costos.
Activos: BTC ETH SOL XRP DOGE (perps USDT), velas 5m.
Regla: cada día 00:00 UTC centro P0 = apertura; niveles geométricos P0·(1+s)^k, k = −5..5. Al cruzar hacia abajo un nivel se compra 1 unidad (límite maker en el nivel); al cruzar hacia arriba se vende 1. Posición acotada a ±5 unidades (unidad = capital/5, apalancamiento máx. 1). A las 24 h se cierra todo a mercado y se recentra.
Llenado: compra si low < nivel, venta si high > nivel (estricto). Recorrido intravela: vela verde O→L→H→C, roja O→H→L→C.
Costos: maker 0,02 % por llenado; cierre diario taker 0,05 % + 0,02 % slippage; funding real sobre la posición en cada corte de 8h.
Pruebas: s ∈ {0,5 %, 1 %, 2 %} × 5 activos = 15. Métrica: retorno diario neto sobre capital.
Criterio desarrollo: media diaria neta > 0, p bootstrap unilateral (bloques de 5 días, 5000) que pase BH q 0,05 sobre 15. Holdout solo para las que pasen: media > 0 y p ≤ 0,05.
Se reporta también la "trampa de acierto": % de idas y vueltas de la grilla ganadoras vs pérdida del inventario al cierre.

## E30 · "Atrapa-mechas" maker en cascadas (lección del vault HLP de Hyperliquid) · agregado 2026-12-10 06:11 UTC
Escrito antes de mirar este aspecto de los datos (las velas 5m de desarrollo ya estaban bajadas para E29; no se analizó nada de esto).
Hipótesis: quien deja liquidez lejos del precio durante liquidaciones en cascada cobra la prima de inmediatez (HLP hizo ~41 % de su ganancia en 2 eventos). Quién paga: el liquidado forzado.
Activos y período: BTC ETH SOL XRP DOGE perps 5m, desarrollo 2022-07-04 → 2024-06-30.
Regla: P_ref = cierre de la vela de hace 12 velas (1 h). Compra límite en P_ref·(1−d) si low < ese nivel (llenado al nivel); espejo en corto: venta límite en P_ref·(1+d) si high > nivel. Salida a mercado al cierre de la vela fill+H. Una posición por activo y lado a la vez.
Parámetros: d ∈ {3 %, 5 %}, H ∈ {1 h, 4 h}, lado ∈ {largo, corto} = 8 pruebas agrupando los 5 activos.
Costos: maker 0,02 % entrada + taker 0,05 % + slippage 0,02 % salida (0,09 % ida y vuelta); funding ignorado (H ≤ 4 h, se declara).
Criterio: media neta por trade > 0, p bootstrap unilateral por bloques de día, BH q 0,05 sobre 8. Holdout una vez para las que pasen.

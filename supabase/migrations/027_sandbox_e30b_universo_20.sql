-- E30b (preregistro engine/docs/prereg-e30b-atrapa-mechas-15-monedas-20261210.md): la regla de E30 sin cambios pasó en
-- 15 monedas nuevas 2022-07→2026-12 (n 2452, EV +0,365 %/trade, PF 1,29, p 0,035). Como estaba preregistrado, el libro
-- wick5m_cascada amplía su universo a 20 monedas. Para que las cascadas simultáneas no queden recortadas por max_open,
-- el tamaño baja de 20 % a 10 % por trade y max_open sube de 5 a 10 (capital virtual USD 100, separado del portafolio).
-- Idempotente. Rollback: volver universe a las 5 monedas originales, notional_pct 0.20, max_open 5.
update public.config
set value = jsonb_set(value, '{strategies}', (
  select jsonb_agg(case when s->>'id' = 'wick5m_cascada'
    then s || '{"notional_pct": 0.10, "max_open": 10, "universe": ["BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","DOGE/USDT",
      "BNB/USDT","ADA/USDT","LINK/USDT","AVAX/USDT","LTC/USDT","DOT/USDT","TRX/USDT","ATOM/USDT","NEAR/USDT","FIL/USDT",
      "UNI/USDT","AAVE/USDT","BCH/USDT","ETC/USDT","XLM/USDT"]}'::jsonb
    else s end order by ord)
  from jsonb_array_elements(value->'strategies') with ordinality as t(s, ord)))
where key = 'sandbox.book'
  and exists (select 1 from jsonb_array_elements(value->'strategies') s where s->>'id' = 'wick5m_cascada');

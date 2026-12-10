-- E30c (preregistro engine/docs/prereg-e30c-atrapa-mechas-d3-sandbox-20261210.md): libro wick5m_d3 en el sandbox de perps
-- (capital VIRTUAL USD 100, separado del portafolio). Misma regla que wick5m_cascada con d = 3 % (≈6 trades/día en E30b,
-- EV +0,19 %, evidencia preliminar: no pasó el holdout de E30). Mismas 20 monedas, 10 % por trade, máx. 10 abiertas.
-- Idempotente: no lo agrega si ya existe. Rollback: quitar el elemento id = 'wick5m_d3' de config sandbox.book -> strategies.
update public.config
set value = jsonb_set(value, '{strategies}', coalesce(value->'strategies', '[]'::jsonb) || '[
  {"id": "wick5m_d3", "tf": "5m", "rmode": "R0", "trig": "W1", "d": 0.03,
   "capital_usd": 100, "notional_pct": 0.10, "max_open": 10,
   "daily_loss_limit_pct": 1.0, "daily_profit_lock_pct": 1.0,
   "universe": ["BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","DOGE/USDT","BNB/USDT","ADA/USDT","LINK/USDT","AVAX/USDT",
                "LTC/USDT","DOT/USDT","TRX/USDT","ATOM/USDT","NEAR/USDT","FIL/USDT","UNI/USDT","AAVE/USDT","BCH/USDT",
                "ETC/USDT","XLM/USDT"]}
]'::jsonb)
where key = 'sandbox.book'
  and not exists (select 1 from jsonb_array_elements(coalesce(value->'strategies', '[]'::jsonb)) s
                  where s->>'id' = 'wick5m_d3');

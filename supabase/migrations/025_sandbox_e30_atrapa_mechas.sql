-- E30 "atrapa-mechas" (preregistro knowledge/claude/prereg-e28-e29-bots-funding-grilla-20261210.md; pasó desarrollo
-- 2022-07→2024-06 y holdout 2024-07→2026-12 el 2026-12-10). Agrega el libro wick5m_cascada al sandbox de perps
-- (capital VIRTUAL USD 100, separado del portafolio). Idempotente: no lo agrega si ya existe.
-- Los límites diarios del libro se fijan en 100 % para no recortar los días de cascada (la regla preregistrada no
-- los tiene). Rollback: quitar el elemento id = 'wick5m_cascada' de config sandbox.book -> strategies.
update public.config
set value = jsonb_set(value, '{strategies}', coalesce(value->'strategies', '[]'::jsonb) || '[
  {"id": "wick5m_cascada", "tf": "5m", "rmode": "R0", "trig": "W1", "d": 0.05,
   "capital_usd": 100, "notional_pct": 0.20, "max_open": 5,
   "daily_loss_limit_pct": 1.0, "daily_profit_lock_pct": 1.0,
   "universe": ["BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","DOGE/USDT"]}
]'::jsonb)
where key = 'sandbox.book'
  and not exists (select 1 from jsonb_array_elements(coalesce(value->'strategies', '[]'::jsonb)) s
                  where s->>'id' = 'wick5m_cascada');

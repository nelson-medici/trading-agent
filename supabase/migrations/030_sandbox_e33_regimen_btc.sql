-- E33 (preregistro engine/docs/prereg-e33-sandbox-regimen-btc-20261215.md): libro regimen_btc_sma100 en el sandbox
-- (capital VIRTUAL USD 100, separado del portafolio). Regla validada en holdout 2023-07→2026-12: largo spot BTC mientras el
-- cierre diario > SMA100; efectivo si no. 100 % del capital del libro, una posición, sin límites diarios.
-- Idempotente: no lo agrega si ya existe. Rollback: quitar el elemento id = 'regimen_btc_sma100' de config sandbox.book -> strategies.
update public.config
set value = jsonb_set(value, '{strategies}', coalesce(value->'strategies', '[]'::jsonb) || '[
  {"id": "regimen_btc_sma100", "tf": "1d", "rmode": "R0", "trig": "SMA", "n": 100,
   "capital_usd": 100, "notional_pct": 1.0, "max_open": 1,
   "daily_loss_limit_pct": 1.0, "daily_profit_lock_pct": 1.0,
   "universe": ["BTC/USDT"]}
]'::jsonb)
where key = 'sandbox.book'
  and not exists (select 1 from jsonb_array_elements(coalesce(value->'strategies', '[]'::jsonb)) s
                  where s->>'id' = 'regimen_btc_sma100');

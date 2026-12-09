-- 2026-12-09 · Entradas sin ventaja validada en sombra (aprobado por Nelson en el hilo "Pasar entradas por score a modo sombra").
-- Deja explícito en config lo que el motor ya hace por defecto (src/risk/entry_mode.py):
--   pools.{core,tactical,equities}.score_entries = 'shadow'  (score: KPI 21,7 %, 0/13 trades ganadores, −11,05 USD)
--   strategies.enabled.<cada una>.mode = 'shadow'            (sin backtest preregistrado, 0/5 en vivo, E19 refutó TA intradía)
-- Las decisiones se siguen registrando (decisions.status = 'shadow') y se resuelven a diario (job shadow_decisions).
-- Idempotente: solo agrega la clave si no existe (no pisa un 'live' puesto a mano). Rollback: poner 'live' en config.

update public.config
   set value = jsonb_set(value, '{score_entries}', '"shadow"'::jsonb, true), updated_at = now()
 where key in ('pools.core', 'pools.tactical', 'pools.equities')
   and not (value ? 'score_entries');

update public.config c
   set value = (
         select jsonb_object_agg(k, case when jsonb_typeof(v) <> 'object' or v ? 'mode' then v else v || '{"mode": "shadow"}'::jsonb end)
           from jsonb_each(c.value) as e(k, v)
       ),
       updated_at = now()
 where c.key = 'strategies.enabled'
   and exists (select 1 from jsonb_each(c.value) as e(k, v) where jsonb_typeof(v) = 'object' and not (v ? 'mode'));

-- Registro de evidencia del portal: esas fuentes pasan de 'paper' a 'shadow' (solo si siguen en 'paper').
update public.config c
   set value = (
         select jsonb_agg(case when e->>'id' in ('scoring', 'orb_intraday', 'donchian_breakout', 'ema_golden_pullback')
                                 and e->>'mode' = 'paper'
                               then e || '{"mode": "shadow"}'::jsonb else e end order by i)
           from jsonb_array_elements(c.value) with ordinality as t(e, i)
       ),
       updated_at = now()
 where c.key = 'evidence.registry'
   and jsonb_typeof(c.value) = 'array'
   and exists (select 1 from jsonb_array_elements(c.value) e
                where e->>'id' in ('scoring', 'orb_intraday', 'donchian_breakout', 'ema_golden_pullback')
                  and e->>'mode' = 'paper');

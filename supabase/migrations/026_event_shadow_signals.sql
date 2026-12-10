-- E31 Parte B: eventos en sombra (preregistro engine/docs/prereg-e31-capturador-eventos-20261210.md).
-- El engine (src/research/event_scanner.py) registra cada evento detectado en velas de 5m cerradas, entrada a la
-- apertura de la vela t+10m, y resuelve a 1 h / 4 h / 24 h con el retorno LARGO crudo y el funding LARGO (positivo = el
-- largo paga). El neto por lado se calcula en la vista. No toca ledger, portafolio ni capital. Idempotente.

create table if not exists public.event_shadow_signals (
  id             uuid primary key default uuid_generate_v4(),
  created_at     timestamptz not null default now(),
  bar_ts         timestamptz not null,          -- apertura de la vela de 5m donde se detectó el evento
  symbol         text not null,                 -- 'BTC/USDT'
  family         text not null,                 -- F1..F7 (preregistro), F8a/F8b liquidaciones, F9a/F9b libro
  fade_side      text not null check (fade_side in ('long', 'short')),
  metric_value   numeric,
  z              numeric,
  window_days    numeric,                       -- ventana previa realmente usada para el z (mínimo 3 días)
  entry_ts       timestamptz not null,          -- bar_ts + 10 min
  entry_price    numeric,                       -- apertura de esa vela; null hasta que existe
  ret_long_1h    numeric,
  ret_long_4h    numeric,
  ret_long_24h   numeric,
  funding_long_1h  numeric,
  funding_long_4h  numeric,
  funding_long_24h numeric,
  pending        boolean not null default true, -- false cuando los tres horizontes están resueltos
  meta           jsonb not null default '{}'::jsonb,
  constraint event_shadow_signals_uniq unique (symbol, family, bar_ts),
  constraint event_shadow_signals_resolved_has_entry
    check ((ret_long_1h is null and ret_long_4h is null and ret_long_24h is null) or entry_price is not null)
);

create index if not exists idx_event_shadow_pending on public.event_shadow_signals (pending) where pending;
create index if not exists idx_event_shadow_bar_ts on public.event_shadow_signals (bar_ts desc);

alter table public.event_shadow_signals enable row level security;
drop policy if exists "authenticated read all" on public.event_shadow_signals;
create policy "authenticated read all" on public.event_shadow_signals for select to authenticated using (true);
revoke all on public.event_shadow_signals from anon;

-- Estadística por familia × variante (fade = lado de la hipótesis, follow = el opuesto) × horizonte, solo filas resueltas.
-- neto_largo = ret − 0,0014 − funding ; neto_corto = −ret − 0,0014 + funding (costo ida y vuelta del preregistro).
create or replace view public.v_event_shadow_stats as
with leg as (
  select s.family, s.bar_ts, h.horizon, v.variant,
         case when (v.variant = 'fade') = (s.fade_side = 'long')
              then h.ret - 0.0014 - coalesce(h.fund, 0)
              else -h.ret - 0.0014 + coalesce(h.fund, 0) end as net
  from public.event_shadow_signals s
  cross join lateral (values ('1h',  s.ret_long_1h,  s.funding_long_1h),
                             ('4h',  s.ret_long_4h,  s.funding_long_4h),
                             ('24h', s.ret_long_24h, s.funding_long_24h)) as h(horizon, ret, fund)
  cross join (values ('fade'), ('follow')) as v(variant)
  where h.ret is not null
)
select family, variant, horizon,
       count(*)                                       as n,
       round((count(*) filter (where net > 0))::numeric / count(*), 4) as win_rate,
       round(avg(net)::numeric, 6)                    as ev_net,
       case when sum(case when net < 0 then -net else 0 end) > 0
            then round((sum(case when net > 0 then net else 0 end)
                        / sum(case when net < 0 then -net else 0 end))::numeric, 3) end as pf,
       max(bar_ts)                                    as last_bar_ts
from leg
group by family, variant, horizon;

alter view public.v_event_shadow_stats set (security_invoker = true);
grant select on public.v_event_shadow_stats to authenticated;

-- Configuración (en caliente). Rollback: value->enabled = false. "symbols" opcional (lista; si falta, los 20 del preregistro).
insert into public.config (key, value, category, description) values ('event_scanner', '{"enabled": true}'::jsonb,
  'research', 'E31 Parte B: escáner de eventos en sombra (OI, flujo, funding, ratios, liquidaciones, libro). Ver engine/src/research/event_scanner.py')
on conflict (key) do nothing;

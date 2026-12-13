-- E13-S: sombra prospectiva del escalonado en capitulación BTC/ETH (preregistro engine/docs/prereg-e13s-sombra-prospectiva-20261213.md).
-- Una fila por evento. Capital VIRTUAL (USD 30 por evento y activo, USD 10 por tramo): no toca ledger, pools, savings ni broker.
-- El engine escribe con service_role; una fila 'closed' no se vuelve a modificar. Idempotente (corre al arrancar el engine).

create table if not exists public.e13_shadow_events (
  id                  uuid primary key default gen_random_uuid(),
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now(),
  shadow_start_ts     timestamptz not null,
  symbol              text not null,
  t1_cross_ts         timestamptz not null,   -- cierre de la vela del cruce T1 (apertura de esa vela + 1 h)
  t1_z                numeric,
  status              text not null check (status in ('open', 'closed')),
  tranches            jsonb not null default '[]'::jsonb,  -- [{level, cross_bar_ts, entry_ts, entry_price}]
  last_bar_ts         timestamptz,
  exit_ts             timestamptz,
  exit_price          numeric,
  exit_reason         text check (exit_reason in ('tiempo', 'stop')),
  mae                 numeric,
  ret_deployed_net    numeric,                -- PRIMARIA: neto sobre capital desplegado (0,20 % por tramo)
  ret_alloc_net       numeric,                -- secundaria informativa: sobre la asignación completa
  single_entry_price  numeric,
  single_exit_price   numeric,
  single_exit_reason  text,
  single_ret_net      numeric,                -- base (a): entrada única en T1
  virtual_alloc_usd   numeric not null default 30,
  pnl_usd             numeric,                -- ret_deployed_net x capital desplegado (USD 10 por tramo ejecutado)
  constraint e13_shadow_events_uniq unique (symbol, t1_cross_ts)
);

create index if not exists idx_e13_shadow_events_status on public.e13_shadow_events (status);

alter table public.e13_shadow_events enable row level security;
drop policy if exists "authenticated read all" on public.e13_shadow_events;
create policy "authenticated read all" on public.e13_shadow_events for select to authenticated using (true);
revoke all on public.e13_shadow_events from anon;

-- Config inicial (encendido). Si la fila ya existe no se pisa. Rollback: value->enabled = false.
insert into public.config (key, value, category, description) values ('e13_shadow', '{
  "enabled": true,
  "symbols": ["BTC/USDT", "ETH/USDT"],
  "alloc_usd": 30
}'::jsonb, 'research', 'Sombra prospectiva E13-S (escalonado en capitulación BTC/ETH). Ver engine/src/research/e13_shadow.py')
on conflict (key) do nothing;

-- E13-S: sombra prospectiva del escalonado en capitulación BTC/ETH (preregistro engine/docs/prereg-e13s-sombra-prospectiva-20261213.md).
-- Una fila por evento. Capital VIRTUAL (USD 30 por evento y activo, USD 10 por tramo): no toca ledger, pools, savings ni broker.
-- El engine escribe con service_role; una fila 'closed' no se modifica ni se borra (trigger). Idempotente (corre al arrancar el engine).
-- Convención de tiempos: t1_cross_ts, last_bar_ts, exit_ts y single_exit_ts son CIERRES de vela (apertura + 1 h);
-- event_end_ts es apertura de la vela del último cruce + 72 h; tranches[].cross_bar_ts y tranches[].entry_ts son APERTURAS de vela
-- (la del cruce y la de entrada, la siguiente).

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
  last_bar_ts         timestamptz,            -- CIERRE de la última vela procesada (apertura + 1 h)
  event_end_ts        timestamptz,            -- apertura de la vela del último cruce + 72 h = `event_end = last_cross + HOLD` del backtest;
                                              -- un evento nuevo exige apertura(cruce) >= event_end_ts + 72 h (autoridad del cooldown)
  stale_alerted_at    timestamptz,            -- ya se alertó que esta fila abierta no se puede recomputar (una sola vez)
  exit_ts             timestamptz,            -- CIERRE de la vela de salida del escalonado
  exit_price          numeric,
  exit_reason         text check (exit_reason in ('tiempo', 'stop')),
  mae                 numeric,
  ret_deployed_net    numeric,                -- PRIMARIA: neto sobre capital desplegado (0,20 % por tramo)
  ret_alloc_net       numeric,                -- secundaria informativa: sobre la asignación completa
  single_entry_price  numeric,
  single_exit_price   numeric,
  single_exit_reason  text,
  single_exit_ts      timestamptz,            -- CIERRE de la vela de salida de la base (a)
  single_ret_net      numeric,                -- base (a): entrada única en T1
  virtual_alloc_usd   numeric not null default 30,
  pnl_usd             numeric,                -- ret_deployed_net x capital desplegado (USD 10 por tramo ejecutado)
  constraint e13_shadow_events_uniq unique (symbol, t1_cross_ts)
);

-- Inmutabilidad en la base: una fila 'closed' no se modifica ni se borra.
create or replace function public.e13_shadow_events_immutable() returns trigger as $$
begin
  if OLD.status = 'closed' then
    raise exception 'e13_shadow_events: la fila % esta cerrada y es inmutable (% bloqueado)', OLD.id, TG_OP;
  end if;
  if TG_OP = 'DELETE' then
    return OLD;
  end if;
  return NEW;
end;
$$ language plpgsql;
drop trigger if exists e13_shadow_events_immutable on public.e13_shadow_events;
create trigger e13_shadow_events_immutable before update or delete on public.e13_shadow_events
  for each row execute function public.e13_shadow_events_immutable();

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

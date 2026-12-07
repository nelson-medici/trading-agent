-- E12 (velas 5m/15m en sombra): tabla propia del registrador, para no mezclarse con strategy_signals.
-- Preregistro: engine/docs/prereg-e12-velas-shadow-20261207.md (enmienda v1.1).
-- Unicidad = (símbolo, marco, patrón, apertura de t): el engine usa upsert ignorando duplicados.
-- RLS: el portal (authenticated) lee; el engine escribe con service_role (no pasa por RLS).

create table if not exists public.candle_shadow_signals (
  id              uuid primary key default uuid_generate_v4(),
  registered_at   timestamptz not null default now(),
  symbol          text not null,
  tf              text not null,
  pattern         text not null,
  direction       smallint not null check (direction in (-1, 1)),
  bar_open_time   timestamptz not null,
  ref_close       numeric,
  atr             numeric,
  b_pct           numeric,
  late            boolean not null default false,
  prereg          text,
  metadata        jsonb not null default '{}'::jsonb,
  constraint candle_shadow_signals_uniq unique (symbol, tf, pattern, bar_open_time)
);

create index if not exists idx_candle_shadow_registered_at on public.candle_shadow_signals (registered_at);
create index if not exists idx_candle_shadow_tf_pattern    on public.candle_shadow_signals (tf, pattern);

alter table public.candle_shadow_signals enable row level security;

drop policy if exists "authenticated read all" on public.candle_shadow_signals;
create policy "authenticated read all" on public.candle_shadow_signals for select to authenticated using (true);

-- Sin políticas de escritura para authenticated; anon no conserva nada.
revoke all on public.candle_shadow_signals from anon;

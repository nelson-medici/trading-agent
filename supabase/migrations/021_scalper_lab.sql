-- Laboratorio 1m en sombra del scalper: registra CADA señal cruda (sin filtros de sesión ni disabled_strategies)
-- y la resuelve a posteriori con velas públicas. No abre sesiones, no opera ni toca capital/ledger.
-- Unicidad = (símbolo, señal, dirección, apertura de la vela 1m t): el engine usa upsert ignorando duplicados.
-- RLS: el portal (authenticated) lee; el engine escribe con service_role (no pasa por RLS).

create table if not exists public.scalper_lab_signals (
  id              uuid primary key default uuid_generate_v4(),
  registered_at   timestamptz not null default now(),
  symbol          text not null,
  signal          text not null,                       -- orb_breakout, vwap_bounce, trend_pullback, bollinger_bounce, rsi_cross, momentum
  direction       smallint not null check (direction in (-1, 1)),
  bar_open_time   timestamptz not null,                -- apertura de la vela 1m cerrada t que disparó la señal
  entry           numeric,
  stop            numeric,
  target          numeric,
  features        jsonb not null default '{}'::jsonb,  -- atr, rsi, vol_ratio, dist_vwap, trend_5m/15m, reason...
  resolved_at     timestamptz,
  outcome         jsonb,
  params_version  text,
  constraint scalper_lab_signals_uniq unique (symbol, signal, direction, bar_open_time)
);

create index if not exists idx_scalper_lab_registered_at on public.scalper_lab_signals (registered_at);
create index if not exists idx_scalper_lab_signal_dir    on public.scalper_lab_signals (signal, direction);
create index if not exists idx_scalper_lab_unresolved    on public.scalper_lab_signals (bar_open_time) where resolved_at is null;

alter table public.scalper_lab_signals enable row level security;

drop policy if exists "authenticated read all" on public.scalper_lab_signals;
create policy "authenticated read all" on public.scalper_lab_signals for select to authenticated using (true);

-- Sin políticas de escritura para authenticated; anon no conserva nada.
revoke all on public.scalper_lab_signals from anon;

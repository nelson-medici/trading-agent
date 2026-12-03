-- RLS en las tablas de investigación que quedaron expuestas a anon/authenticated sin políticas.
-- Patrón del resto del esquema: el portal (authenticated) lee; el engine escribe con service_role,
-- que no pasa por RLS. Única escritura desde el portal: encolar backtests (status 'pending').
-- Sin política para anon: con la clave pública sin sesión no se ve nada.

alter table public.strategy_signals   enable row level security;
alter table public.backtest_results   enable row level security;
alter table public.backtest_jobs      enable row level security;
alter table public.trade_analyses     enable row level security;
alter table public.trade_postmortems  enable row level security;
alter table public.timing_predictions enable row level security;

drop policy if exists "authenticated read all" on public.strategy_signals;
drop policy if exists "authenticated read all" on public.backtest_results;
drop policy if exists "authenticated read all" on public.backtest_jobs;
drop policy if exists "authenticated read all" on public.trade_analyses;
drop policy if exists "authenticated read all" on public.trade_postmortems;
drop policy if exists "authenticated read all" on public.timing_predictions;
drop policy if exists "authenticated enqueue backtest" on public.backtest_jobs;

create policy "authenticated read all" on public.strategy_signals   for select to authenticated using (true);
create policy "authenticated read all" on public.backtest_results   for select to authenticated using (true);
create policy "authenticated read all" on public.backtest_jobs      for select to authenticated using (true);
create policy "authenticated read all" on public.trade_analyses     for select to authenticated using (true);
create policy "authenticated read all" on public.trade_postmortems  for select to authenticated using (true);
create policy "authenticated read all" on public.timing_predictions for select to authenticated using (true);

create policy "authenticated enqueue backtest" on public.backtest_jobs
  for insert to authenticated with check (status = 'pending');

-- Por las dudas: que anon no conserve grants directos sobre estas tablas.
revoke all on public.strategy_signals, public.backtest_results, public.backtest_jobs,
           public.trade_analyses, public.trade_postmortems, public.timing_predictions from anon;

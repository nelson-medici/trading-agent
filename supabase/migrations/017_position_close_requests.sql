-- Cierre manual de posiciones: el portal PIDE, el engine EJECUTA.
-- Antes el botón "Cerrar" insertaba en trades y borraba positions desde el browser: no pasaba por el
-- broker, calculaba comisión a mano y además fallaba por RLS (trades/positions son solo lectura
-- para authenticated). Ahora deja un pedido y el engine lo resuelve vendiendo por el broker
-- (paper o testnet/Alpaca según el modo) y registrando el trade con el mismo código que stop/target.

create table if not exists public.position_close_requests (
  id            uuid primary key default gen_random_uuid(),
  position_id   uuid not null,
  symbol        text not null,
  pool          text not null,
  status        text not null default 'pending' check (status in ('pending','processing','done','failed','not_found')),
  requested_by  text,
  requested_at  timestamptz not null default now(),
  processed_at  timestamptz,
  exit_price    numeric,
  pnl_usd       numeric,
  error         text
);
create index if not exists idx_close_requests_pending on public.position_close_requests (status, requested_at) where status = 'pending';

alter table public.position_close_requests enable row level security;
create policy "authenticated read all" on public.position_close_requests for select to authenticated using (true);
create policy "authenticated request close" on public.position_close_requests
  for insert to authenticated with check (status = 'pending');
revoke all on public.position_close_requests from anon;

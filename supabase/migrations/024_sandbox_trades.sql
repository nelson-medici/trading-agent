-- Sandbox de perps simulado (E27): capital VIRTUAL propio, separado del portafolio operativo.
-- No toca ledger, pools, positions ni savings del portafolio. El engine escribe con service_role; el portal lee.
-- Idempotente (corre al arrancar el engine).

create table if not exists public.sandbox_trades (
  id            uuid primary key default uuid_generate_v4(),
  created_at    timestamptz not null default now(),
  strategy_id   text not null,
  tf            text not null,
  symbol        text not null,
  side          smallint not null check (side in (-1, 1)),
  status        text not null check (status in ('pending', 'open', 'closed', 'cancelled')),
  regime        smallint,
  signal_ts     timestamptz not null,
  last_bar_ts   timestamptz,
  limit_price   numeric not null,
  tp            numeric not null,
  sl            numeric not null,
  atr           numeric,
  notional_usd  numeric not null,
  bars_waited   integer not null default 0,
  bars_held     integer not null default 0,
  entry_ts      timestamptz,
  entry_price   numeric,
  exit_ts       timestamptz,
  exit_price    numeric,
  exit_reason   text,
  gross_ret     numeric,
  cost_ret      numeric,
  net_ret       numeric,
  pnl_usd       numeric,
  savings_usd   numeric,
  constraint sandbox_trades_uniq unique (strategy_id, symbol, signal_ts)
);

create index if not exists idx_sandbox_trades_status on public.sandbox_trades (status);
create index if not exists idx_sandbox_trades_exit_ts on public.sandbox_trades (exit_ts);

alter table public.sandbox_trades enable row level security;
drop policy if exists "authenticated read all" on public.sandbox_trades;
create policy "authenticated read all" on public.sandbox_trades for select to authenticated using (true);
revoke all on public.sandbox_trades from anon;

-- Resumen diario (día UTC) para el portal y la revisión diaria.
create or replace view public.v_sandbox_daily as
select (exit_ts at time zone 'utc')::date as day,
       strategy_id,
       count(*)                                  as trades,
       count(*) filter (where pnl_usd > 0)       as wins,
       round(sum(pnl_usd)::numeric, 4)           as pnl_usd,
       round(sum(savings_usd)::numeric, 4)       as savings_usd,
       round(avg(net_ret)::numeric * 100, 4)     as ev_pct,
       case when sum(case when pnl_usd < 0 then -pnl_usd else 0 end) > 0
            then round((sum(case when pnl_usd > 0 then pnl_usd else 0 end)
                        / sum(case when pnl_usd < 0 then -pnl_usd else 0 end))::numeric, 3) end as pf
from public.sandbox_trades
where status = 'closed'
group by 1, 2;

alter view public.v_sandbox_daily set (security_invoker = true);
grant select on public.v_sandbox_daily to authenticated;

-- Última vela procesada de las operaciones terminadas por (estrategia, símbolo): el engine no vuelve a señalar en
-- esa vela ni antes (paridad con el backtest; sin el tope de 1000 filas de PostgREST).
create or replace view public.v_sandbox_last_end as
select strategy_id, symbol, max(last_bar_ts) as last_bar_ts
from public.sandbox_trades
where status in ('closed', 'cancelled')
group by 1, 2;
alter view public.v_sandbox_last_end set (security_invoker = true);
grant select on public.v_sandbox_last_end to authenticated;

-- Configuración inicial del sandbox (encendido). Si la fila ya existe no se pisa (cambios en caliente desde config).
-- Rollback: value->enabled = false. Capital VIRTUAL, separado del portafolio de USD 400.
insert into public.config (key, value, category, description) values ('sandbox.book', '{
  "enabled": true,
  "savings_pct": 0.40,
  "daily_loss_limit_pct": 0.03,
  "daily_profit_lock_pct": 0.03,
  "strategies": [
    {"id": "swing1h_tendencia", "tf": "1h", "rmode": "R1", "trig": "P2", "a": 2, "b": 3,
     "capital_usd": 100, "notional_pct": 0.20, "max_open": 5,
     "universe": ["BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","BNB/USDT","DOGE/USDT","ADA/USDT","LINK/USDT",
                  "AVAX/USDT","LTC/USDT","TRX/USDT","DOT/USDT","NEAR/USDT","INJ/USDT","OP/USDT","APT/USDT",
                  "FIL/USDT","ATOM/USDT","ARB/USDT","SUI/USDT"]},
    {"id": "scalp5m_control_acierto", "tf": "5m", "rmode": "R1", "trig": "P3", "a": 1, "b": 3,
     "capital_usd": 100, "notional_pct": 0.10, "max_open": 12,
     "universe": ["BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","BNB/USDT","DOGE/USDT","ADA/USDT","LINK/USDT",
                  "AVAX/USDT","LTC/USDT","TRX/USDT","DOT/USDT"]}
  ]
}'::jsonb, 'sandbox', 'Sandbox de perps E27 (capital virtual por estrategia; no toca el portafolio). Ver engine/src/sandbox/book.py')
on conflict (key) do nothing;

-- KPI "% de acierto del sistema" calculado en SQL (no en la UI).
-- hit_rate = correct / n_resolved (parciales y vencidas cuentan como no acierto).
-- hit_rate_decisive = correct / (correct + wrong).
-- Intervalo de Wilson 95 % (z = 1.96) para hit_rate.
-- PRELIMINAR: sin EV ni comparación contra baseline.

create or replace view public.v_hit_rate_kpi as
with scoped as (
  select w.win, p.source, p.status
  from public.predictions p
  cross join lateral (
    values ('all'::text, true),
           ('30d'::text, p.predicted_at >= now() - interval '30 days')
  ) as w(win, included)
  where w.included
),
by_source as (
  select win, source, status from scoped
  union all
  select win, 'all'::text as source, status from scoped
),
agg as (
  select
    win as "window",
    source,
    count(*)::int                                   as n_emitted,
    count(*) filter (where status <> 'pending')::int as n_resolved,
    count(*) filter (where status = 'correct')::int  as correct,
    count(*) filter (where status = 'wrong')::int    as wrong,
    count(*) filter (where status = 'partial')::int  as partial,
    count(*) filter (where status = 'expired')::int  as expired
  from by_source
  group by win, source
)
select
  "window", source, n_emitted, n_resolved, correct, wrong, partial, expired,
  case when n_resolved > 0 then correct::numeric / n_resolved end as hit_rate,
  case when correct + wrong > 0 then correct::numeric / (correct + wrong) end as hit_rate_decisive,
  case when n_resolved > 0 then
    ( (correct::numeric / n_resolved) + 1.96^2 / (2 * n_resolved)
      - 1.96 * sqrt( ((correct::numeric / n_resolved) * (1 - correct::numeric / n_resolved) + 1.96^2 / (4 * n_resolved)) / n_resolved ) )
    / (1 + 1.96^2 / n_resolved)
  end as wilson_lo,
  case when n_resolved > 0 then
    ( (correct::numeric / n_resolved) + 1.96^2 / (2 * n_resolved)
      + 1.96 * sqrt( ((correct::numeric / n_resolved) * (1 - correct::numeric / n_resolved) + 1.96^2 / (4 * n_resolved)) / n_resolved ) )
    / (1 + 1.96^2 / n_resolved)
  end as wilson_hi
from agg;

alter view public.v_hit_rate_kpi set (security_invoker = true);
revoke all on public.v_hit_rate_kpi from anon;
grant select on public.v_hit_rate_kpi to authenticated;

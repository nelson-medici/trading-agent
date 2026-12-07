-- KPI "% de acierto del sistema" calculado en SQL (no en la UI).
-- Universo: predicciones direccionales (bias bullish/bearish). Las 'neutral' se cuentan aparte
-- (el evaluador las califica siempre 'partial').
-- Evaluadas = correct + wrong + partial. 'expired' significa que el evaluador NO tuvo datos para
-- calificar (sin velas/cierre): se excluye del denominador y se muestra como "sin datos".
-- hit_rate = correct / evaluadas (parcial = no acierto). hit_rate_decisive = correct / (correct + wrong).
-- Wilson 95 % (z = 1.96) para hit_rate. PRELIMINAR: sin EV, sin base y mezcla fuentes de semántica distinta.

create or replace view public.v_hit_rate_kpi as
with scoped as (
  select w.win, p.source, p.status, p.bias
  from public.predictions p
  cross join lateral (
    values ('all'::text, true),
           ('30d'::text, p.predicted_at >= now() - interval '30 days')
  ) as w(win, included)
  where w.included
),
by_source as (
  select win, source, status, bias from scoped
  union all
  select win, 'all'::text as source, status, bias from scoped
),
agg as (
  select
    win as "window",
    source,
    count(*) filter (where bias in ('bullish','bearish'))::int                                   as n_emitted,
    count(*) filter (where bias in ('bullish','bearish') and status in ('correct','wrong','partial'))::int as n_resolved,
    count(*) filter (where bias in ('bullish','bearish') and status = 'correct')::int            as correct,
    count(*) filter (where bias in ('bullish','bearish') and status = 'wrong')::int              as wrong,
    count(*) filter (where bias in ('bullish','bearish') and status = 'partial')::int            as partial,
    count(*) filter (where bias in ('bullish','bearish') and status = 'expired')::int            as no_data,
    count(*) filter (where bias in ('bullish','bearish') and status = 'pending')::int            as pending,
    count(*) filter (where bias not in ('bullish','bearish') or bias is null)::int               as neutral_excluded
  from by_source
  group by win, source
)
select
  "window", source, n_emitted, n_resolved, correct, wrong, partial, no_data, pending, neutral_excluded,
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

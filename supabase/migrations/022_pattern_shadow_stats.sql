-- Medición prospectiva (en sombra) de los patrones que el motor detecta y avisa sin operar.
-- Cada trigger confirmado (pattern_triggers.status = 'triggered', 1h) se resuelve con las velas de ohlcv:
--   entrada = apertura de la primera vela 1h con ts >= triggered_at; salida = cierre 11 h después (12 velas);
--   dirección = bias; costo 0,25 % ida y vuelta (igual que E19/E23). Un evento por símbolo/patrón/sesgo/hora.
-- Solo lectura: no opera, no toca capital ni ledger. Excluye created_by = 'adaptive_scan' (re-chequeos, no eventos).
-- El portal la muestra al lado de la estadística histórica de E23. DESCRIPTIVA: pocos días y un solo régimen.

create or replace view public.v_pattern_shadow_stats as
with ev as (
  select distinct on (symbol, pattern_name, bias, date_trunc('hour', triggered_at))
         created_by, symbol, pattern_name, bias, triggered_at
  from public.pattern_triggers
  where status = 'triggered'
    and created_by in ('auto_analyzer', 'candle_watcher')
    and timeframe = '1h'
    and triggered_at is not null
    and bias in ('bullish', 'bearish')
  order by symbol, pattern_name, bias, date_trunc('hour', triggered_at), triggered_at
),
r as (
  select ev.created_by, ev.pattern_name, ev.bias, ev.triggered_at,
         (case when ev.bias = 'bullish' then x.close / e.open - 1 else 1 - x.close / e.open end) - 0.0025 as net
  from ev
  join lateral (
    select o.ts, o.open from public.ohlcv o
    where o.symbol = ev.symbol and o.timeframe = '1h' and o.ts >= ev.triggered_at
    order by o.ts limit 1
  ) e on true
  join lateral (
    select o.close from public.ohlcv o
    where o.symbol = ev.symbol and o.timeframe = '1h' and o.ts = e.ts + interval '11 hours'
  ) x on true
  where e.open > 0
)
select
  created_by                                        as source,
  pattern_name,
  bias,
  count(*)::int                                     as n,
  count(*) filter (where net > 0)::int              as wins,
  (100 * avg(net))::numeric(10,3)                   as ev_net_pct,
  (sum(net) filter (where net > 0)
     / nullif(-sum(net) filter (where net <= 0), 0))::numeric(10,2) as profit_factor,
  count(distinct triggered_at::date)::int           as days,
  min(triggered_at)                                 as first_at,
  max(triggered_at)                                 as last_at
from r
group by created_by, pattern_name, bias;

alter view public.v_pattern_shadow_stats set (security_invoker = true);
revoke all on public.v_pattern_shadow_stats from anon;
grant select on public.v_pattern_shadow_stats to authenticated;

-- Registro de evidencia: E23 (idempotente; no toca las demás entradas).
update public.config
   set value = value || '[{
     "id": "e23_patrones",
     "label": "Patrones chartistas, velas y Analizar del portal (E23)",
     "verticals": ["core", "tactical"],
     "status": "refutado",
     "mode": "shadow",
     "trade_tags": [],
     "preregistered_at": "2026-12-09",
     "hypothesis": "Algún patrón chartista, patrón de vela, veredicto BUY/SELL de Analizar o dirección de la proyección deja EV neto > 0 después de 0,25 % de costo.",
     "acceptance": "Desarrollo 2021-03 a 2024-06, 10 monedas, 1h y 4h: n >= 100, EV neto > 0, PF > 1 y sobrevivir Benjamini-Hochberg q 0,05; luego holdout sellado una sola vez.",
     "result": "19 unidades con muestra suficiente, ninguna pasa. Mejor p sin corregir: Marubozu alcista 0,043 y proyección alcista 0,047 (umbral 0,0026). Score contextual IC -0,017. Holdout sin abrir.",
     "doc": "engine/docs/resultados-e23-patrones-y-analizar-20261209.md",
     "next": "Sombra prospectiva en v_pattern_shadow_stats; el portal muestra la estadística medida y no emite BUY/SELL sin ventaja validada."
   }]'::jsonb
 where key = 'evidence.registry'
   and jsonb_typeof(value) = 'array'
   and not exists (select 1 from jsonb_array_elements(value) e where e->>'id' = 'e23_patrones');

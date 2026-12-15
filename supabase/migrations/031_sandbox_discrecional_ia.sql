-- D1: libro discrecional de IA (preregistro engine/docs/prereg-d1-discrecional-ia-20261215.md).
-- Las decisiones de Claude viven en predictions (source = 'discretionary_claude'); el engine las resuelve en
-- sandbox_trades (strategy_id = 'ai_discretionary'). Capital VIRTUAL USD 100: no toca ledger, pools, savings ni broker.
-- Idempotente (corre al arrancar el engine). Sin BEGIN/COMMIT.

-- Inmutabilidad de las decisiones discrecionales: no se borran y sus campos de decisión no cambian.
-- El evaluador de predictions sigue pudiendo escribir status, eval_at, price_at_eval, actual_move_pct,
-- high_after, low_after, hit_target, hit_stop, target_hit_at, stop_hit_at y notes.
create or replace function public.discretionary_predictions_immutable() returns trigger as $$
begin
  if tg_op = 'DELETE' then
    if old.source like 'discretionary_%' then
      raise exception 'decision discrecional % inmutable: no se borra', old.id;
    end if;
    return old;
  end if;
  if new.source like 'discretionary_%' and old.source is distinct from new.source then
    raise exception 'una prediccion no puede convertirse en decision discrecional (%)', old.id;
  end if;
  if old.source like 'discretionary_%' and (
       new.symbol is distinct from old.symbol or new.pool is distinct from old.pool
    or new.source is distinct from old.source or new.predicted_at is distinct from old.predicted_at
    or new.bias is distinct from old.bias or new.confidence is distinct from old.confidence
    or new.price_at_prediction is distinct from old.price_at_prediction
    or new.expected_target is distinct from old.expected_target
    or new.expected_stop is distinct from old.expected_stop
    or new.expected_move_pct is distinct from old.expected_move_pct
    or new.eval_window_hours is distinct from old.eval_window_hours
    or new.context is distinct from old.context or new.created_at is distinct from old.created_at) then
    raise exception 'decision discrecional % inmutable: registrar una fila nueva (context.action=close)', old.id;
  end if;
  return new;
end;
$$ language plpgsql;

drop trigger if exists trg_discretionary_predictions_immutable on public.predictions;
create trigger trg_discretionary_predictions_immutable
  before update or delete on public.predictions
  for each row execute function public.discretionary_predictions_immutable();

-- Una decisión nueva no puede fecharse en el pasado (registro prospectivo): predicted_at >= now() (hora de la
-- transacción; el valor por defecto de la columna es justamente now()).
create or replace function public.discretionary_predictions_prospective() returns trigger as $$
begin
  if new.source like 'discretionary_%' and new.predicted_at < now() then
    raise exception 'decision discrecional con predicted_at en el pasado (%): no es prospectiva', new.predicted_at;
  end if;
  return new;
end;
$$ language plpgsql;

drop trigger if exists trg_discretionary_predictions_prospective on public.predictions;
create trigger trg_discretionary_predictions_prospective
  before insert on public.predictions
  for each row execute function public.discretionary_predictions_prospective();

-- Vínculo explícito operación -> decisión (dos decisiones del mismo activo con la misma hora no se confunden).
alter table public.sandbox_trades add column if not exists decision_id uuid;
create unique index if not exists sandbox_trades_decision_uniq on public.sandbox_trades (decision_id)
  where decision_id is not null;

-- Configuración (encendido). Rollback: value->enabled = false (en caliente).
insert into public.config (key, value, category, description) values ('sandbox.discretionary', '{
  "enabled": true,
  "capital_usd": 100,
  "savings_pct": 0.40,
  "max_gross_leverage": 3.0,
  "cache_symbols": ["BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","BNB/USDT","DOGE/USDT","HYPE/USDT","SUI/USDT",
                    "LINK/USDT","AVAX/USDT","ENA/USDT","AAVE/USDT","TRX/USDT","LTC/USDT","ADA/USDT","NEAR/USDT",
                    "TIA/USDT","INJ/USDT","FET/USDT","PEPE/USDT"]
}'::jsonb, 'sandbox', 'Libro discrecional de IA D1 (decisiones de Claude en predictions; resueltas por src/sandbox/discretionary.py)')
on conflict (key) do nothing;

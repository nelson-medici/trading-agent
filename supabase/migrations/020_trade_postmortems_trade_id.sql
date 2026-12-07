-- Dedupe de postmortems por trade_id (antes por precios). trades.id es uuid.
-- Índice único parcial: las filas históricas sin trade_id no entran en la restricción.
alter table trade_postmortems add column if not exists trade_id uuid;
create unique index if not exists uq_trade_postmortems_trade_id on trade_postmortems(trade_id) where trade_id is not null;

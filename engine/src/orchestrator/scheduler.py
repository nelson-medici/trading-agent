"""APScheduler con jobs."""
import asyncio
from datetime import datetime, timedelta, timezone
import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from src.orchestrator import jobs

log = structlog.get_logger()

# misfire_grace_time: the default (1s) silently SKIPS a job whenever the event loop
# is busy at its fire time. The DB client is synchronous, so that happens constantly
# and low-frequency jobs (prediction evaluator, auto-tuner) were never running.
scheduler = AsyncIOScheduler(
    timezone="UTC",
    job_defaults={"misfire_grace_time": 300, "coalesce": True, "max_instances": 1},
)


def setup_jobs() -> None:
    # Heartbeat cada 1 min
    scheduler.add_job(jobs.heartbeat, IntervalTrigger(minutes=1), id="hb", max_instances=1)

    # Ingesta mercado cada hora (al minuto 5)
    scheduler.add_job(jobs.ingest_market_data, CronTrigger(minute=5), id="ingest_market", max_instances=1)

    # Noticias cada 30 min (placeholder por ahora)
    scheduler.add_job(jobs.ingest_news, IntervalTrigger(minutes=30), id="ingest_news", max_instances=1)

    # Features + scoring cada hora (minuto 15)
    scheduler.add_job(jobs.compute_features_and_score, CronTrigger(minute=15), id="score", max_instances=1)

    # Evaluar decisiones cada hora (minuto 20)
    scheduler.add_job(jobs.evaluate_decisions, CronTrigger(minute=20), id="decide", max_instances=1)

    # Watch candidates cada 15 min
    scheduler.add_job(jobs.watch_candidates, IntervalTrigger(minutes=15), id="watch_c", max_instances=1)

    # Watch positions cada 5 min (critical)
    scheduler.add_job(jobs.watch_positions, IntervalTrigger(minutes=5), id="watch_p", max_instances=1)

    # Reconcile orders cada 5 min
    scheduler.add_job(jobs.reconcile_orders, IntervalTrigger(minutes=5), id="reconcile", max_instances=1)
    # Cierres manuales pedidos desde el portal: el engine vende por el broker
    scheduler.add_job(jobs.process_close_requests, IntervalTrigger(seconds=30), id="close_requests",
                      max_instances=1, coalesce=True)

    # Equity snapshot cada 15 min
    scheduler.add_job(jobs.snapshot_equity, IntervalTrigger(minutes=15), id="equity", max_instances=1)

    # Strategies cada 30 min (ORB y futuras)
    scheduler.add_job(jobs.evaluate_strategies, IntervalTrigger(minutes=30), id="strategies", max_instances=1)

    # Backtest queue cada 1 min (procesa jobs disparados desde el portal)
    scheduler.add_job(jobs.process_backtest_queue, IntervalTrigger(minutes=1), id="backtest_queue", max_instances=1)

    # Scalper: tick de sesión cada 15 s (barato si no hay sesión) + detector cada 3 min
    scheduler.add_job(jobs.run_scalper_tick, IntervalTrigger(seconds=15), id="scalper_tick",
                      max_instances=1, coalesce=True, misfire_grace_time=10)
    scheduler.add_job(jobs.detect_scalper_opportunities, IntervalTrigger(minutes=3), id="scalper_scan",
                      max_instances=1, coalesce=True)

    # Pattern trigger monitor cada 1 min
    # Rebote tras capitulación: revisa cada 2 min; solo baja velas cuando cierra una hora nueva
    scheduler.add_job(jobs.run_capitulation_bounce, IntervalTrigger(minutes=2), id="capitulation_bounce",
                      max_instances=1)

    # Core · acumulación escalonada en piso de ciclo (E26): revisa cada hora, actúa una vez por semana cerrada
    scheduler.add_job(jobs.run_core_accum, CronTrigger(minute=12), id="core_accum", max_instances=1, coalesce=True)

    # Acciones intradía: velas de 5m de Alpaca + ORB de apertura NY + Silver Bullet, 20 s después
    # de cada cierre de vela de 5m, solo con el mercado abierto (el job lo verifica).
    scheduler.add_job(jobs.run_equities_intraday, CronTrigger(minute="*/5", second=20), id="equities_intraday",
                      max_instances=1, coalesce=True, misfire_grace_time=60)

    scheduler.add_job(jobs.run_trigger_monitor, IntervalTrigger(minutes=1), id="trigger_monitor",
                      max_instances=1, coalesce=True)

    # Auto-analyzer: detecta patrones chartistas y crea triggers cada 15 min
    scheduler.add_job(jobs.run_auto_analyzer, IntervalTrigger(minutes=15), id="auto_analyzer",
                      max_instances=1, coalesce=True)

    # Candle Watcher: escanea price action en cada cierre de vela (cada hora, minuto 10)
    # Corre después de la ingesta (min 5) y antes del scoring (min 15)
    scheduler.add_job(jobs.run_candle_watcher, CronTrigger(minute=10), id="candle_watcher",
                      max_instances=1, coalesce=True)

    # E12: registrador prospectivo de patrones de velas 5m/15m (solo sombra), 40 s después de cada cierre de 5m
    scheduler.add_job(jobs.run_candle_shadow, CronTrigger(minute="*/5", second=40), id="candle_shadow",
                      max_instances=1, coalesce=True, misfire_grace_time=60)

    # Laboratorio 1m del scalper (solo sombra): registra señales crudas cada minuto (+20 s) y las resuelve cada 5 min
    scheduler.add_job(jobs.run_scalper_lab_record, CronTrigger(minute="*", second=20), id="scalper_lab_record",
                      max_instances=1, coalesce=True, misfire_grace_time=30)
    scheduler.add_job(jobs.run_scalper_lab_resolve, CronTrigger(minute="*/5", second=50), id="scalper_lab_resolve",
                      max_instances=1, coalesce=True, misfire_grace_time=60)

    # E27: sandbox de perps simulado (capital virtual propio, no toca el portafolio), 30 s después de cada cierre de 5m
    scheduler.add_job(jobs.run_sandbox_book, CronTrigger(minute="*/5", second=30), id="sandbox_book",
                      max_instances=1, coalesce=True, misfire_grace_time=60)

    # D1: libro discrecional de IA (decisiones de Claude en predictions, resueltas por código), 40 s tras el cierre de 5m
    scheduler.add_job(jobs.run_sandbox_discretionary, CronTrigger(minute="*/5", second=40), id="sandbox_discretionary",
                      max_instances=1, coalesce=True, misfire_grace_time=60)

    # E13-S: sombra prospectiva del escalonado en capitulación BTC/ETH (preregistro
    # engine/docs/prereg-e13s-sombra-prospectiva-20261213.md); velas 1h cerradas, minuto :04
    scheduler.add_job(jobs.run_e13_shadow, CronTrigger(minute=4), id="e13_shadow",
                      max_instances=1, coalesce=True, misfire_grace_time=600)

    # E31 Parte B: escáner de eventos en sombra (OI, flujo, funding, ratios, liquidaciones, libro), 45 s tras el cierre de 5m
    scheduler.add_job(jobs.run_event_scanner, CronTrigger(minute="*/5", second=45), id="event_scanner",
                      max_instances=1, coalesce=True, misfire_grace_time=60)
    scheduler.add_job(jobs.run_event_scanner_report, CronTrigger(hour=0, minute=55), id="event_scanner_report",
                      max_instances=1, coalesce=True, misfire_grace_time=600)

    # E17: salud del grabador de microestructura (proceso aparte); avisa si se detuvo
    scheduler.add_job(jobs.run_recorder_health, IntervalTrigger(minutes=30), id="recorder_health",
                      max_instances=1, coalesce=True)

    # Attention levels: evalúa qué símbolos necesitan más frecuencia (cada 15 min)
    scheduler.add_job(jobs.update_attention_levels, IntervalTrigger(minutes=15), id="attention_levels",
                      max_instances=1, coalesce=True)

    # Adaptive scan: monitoreo intensivo para símbolos en watching/active (cada 5 min)
    scheduler.add_job(jobs.run_adaptive_scan, IntervalTrigger(minutes=5), id="adaptive_scan",
                      max_instances=1, coalesce=True)

    # Sentiment scan: corre el provider de sentimiento cada 30 min
    scheduler.add_job(jobs.run_sentiment_scan, IntervalTrigger(minutes=30), id="sentiment",
                      max_instances=1, coalesce=True)

    # Savings: transfiere el 40 % de cada ganancia neta realizada (idempotente; único lugar que lo hace)
    scheduler.add_job(jobs.run_savings_reconcile, IntervalTrigger(minutes=1), id="savings_reconcile",
                      max_instances=1, coalesce=True)

    # Prediction evaluator: evalúa predicciones vencidas cada 15 min
    scheduler.add_job(jobs.evaluate_pending_predictions, IntervalTrigger(minutes=15), id="prediction_eval",
                      max_instances=1, coalesce=True)

    # Auto-tuner: analiza performance y ajusta parámetros cada 6h
    scheduler.add_job(jobs.run_auto_tuner, CronTrigger(hour="*/6", minute=30), id="auto_tuner",
                      max_instances=1, coalesce=True)

    # Fear & Greed cada 4h (y al arrancar)
    scheduler.add_job(jobs.fetch_fear_greed, CronTrigger(hour="*/4", minute=35), id="fear_greed",
                      max_instances=1, coalesce=True, misfire_grace_time=3600)

    # Rollovers y reports
    # Pronóstico de horizonte (7/30/90/365 d): intenta cada hora y registra una sola vez por día UTC (el job
    # es idempotente). Con una única hora fija, una notebook suspendida a esa hora perdía el día entero.
    scheduler.add_job(jobs.run_horizon_forecast, CronTrigger(minute=40), id="horizon_forecast",
                      max_instances=1, coalesce=True, misfire_grace_time=3600)
    # Investigación: diario de Yahoo → data/daily + backtest económico de pivotes (una sola vez, solo desarrollo)
    scheduler.add_job(jobs.run_daily_history, CronTrigger(hour=0, minute=50), id="daily_history",
                      max_instances=1, coalesce=True, misfire_grace_time=3600)
    scheduler.add_job(jobs.run_daily_history, DateTrigger(run_date=datetime.now(timezone.utc) + timedelta(seconds=90)),
                      id="daily_history_boot", max_instances=1)
    # Investigación E13 (entrada escalonada en capitulación): corrida única diferida, solo si no existe data/e13_dev.json
    scheduler.add_job(jobs.run_e13_dev, DateTrigger(run_date=datetime.now(timezone.utc) + timedelta(seconds=150)),
                      id="e13_dev_boot", max_instances=1)
    # Postmortem automático de todo trade cerrado (todas las verticales), idempotente
    # Sombra de entradas sin ventaja validada (score, estrategias): resolución diaria 00:50 UTC
    scheduler.add_job(jobs.run_shadow_decisions_job, CronTrigger(hour=0, minute=50), id="shadow_decisions",
                      max_instances=1, coalesce=True)
    scheduler.add_job(jobs.run_postmortem_sweep_job, IntervalTrigger(minutes=30), id="postmortem_sweep",
                      max_instances=1, coalesce=True, misfire_grace_time=600)
    scheduler.add_job(jobs.run_postmortem_backfill_job,
                      DateTrigger(run_date=datetime.now(timezone.utc) + timedelta(seconds=120)),
                      id="postmortem_backfill_boot", max_instances=1)
    scheduler.add_job(jobs.backup_db, CronTrigger(hour=4, minute=0), id="backup")
    scheduler.add_job(jobs.daily_report, CronTrigger(hour=23, minute=55), id="daily")
    scheduler.add_job(jobs.weekly_review, CronTrigger(day_of_week="sun", hour=23, minute=0), id="weekly")
    scheduler.add_job(jobs.rollover_daily_dd, CronTrigger(hour=0, minute=0), id="dd_d")
    scheduler.add_job(jobs.rollover_weekly_dd, CronTrigger(day_of_week="mon", hour=0, minute=0), id="dd_w")


async def prepare_ledger() -> None:
    """Fija (una sola vez) el corte del ledger con comisión de dos puntas, ANTES de registrar jobs."""
    try:
        from src.core.db import get_db
        from src.portfolio.savings import ensure_ledger_cutover
        cutover = await ensure_ledger_cutover(get_db())
        log.info("ledger_cutover", since=cutover.isoformat())
    except Exception as e:
        log.error("ledger_cutover_failed", error=str(e), exc_info=True)


async def run_startup_jobs() -> None:
    """
    Corre los jobs principales una vez al arrancar, para no esperar
    al próximo trigger horario.
    """
    log.info("startup_jobs_begin")
    try:
        await jobs.heartbeat()
        await jobs.check_brokers()
        await jobs.run_capitulation_bounce()   # sensible al tiempo: la ventaja se pierde en horas
        await jobs.ingest_market_data()
        await jobs.run_candle_watcher()
        await jobs.compute_features_and_score()
        await jobs.evaluate_decisions()
        await jobs.evaluate_strategies()
        await jobs.snapshot_equity()
        await jobs.watch_positions()
        await jobs.run_horizon_forecast()    # idempotente por día; así el primer arranque ya registra
        await jobs.fetch_fear_greed()       # contexto de mercado al arrancar
        log.info("startup_jobs_done")
    except Exception as e:
        log.error("startup_jobs_failed", error=str(e), exc_info=True)

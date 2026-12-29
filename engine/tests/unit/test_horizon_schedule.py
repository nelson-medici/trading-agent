"""El pronóstico diario no puede perderse porque la notebook estuvo suspendida a una hora fija."""
import asyncio
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.forecast import horizon_job
from src.orchestrator import scheduler as sched_mod


class FakeDB:
    def __init__(self):
        self.rows = []
        self.inserts = 0

    async def select(self, table, *args, filters=None, order_by=None, limit=None, **kw):
        if table != "predictions":
            return []
        out = [r for r in self.rows if all(r.get(k) == v for k, v in (filters or {}).items())]
        return sorted(out, key=lambda r: r["predicted_at"], reverse=True)[:limit]

    async def insert(self, table, row):
        self.inserts += 1
        self.rows.extend(row if isinstance(row, list) else [row])
        return {}


@pytest.fixture
def fake_db(monkeypatch):
    db = FakeDB()
    closes = 100 * np.exp(np.cumsum(np.random.default_rng(7).normal(0.0005, 0.03, 3000)))
    monkeypatch.setattr("src.core.db.get_db", lambda: db)
    monkeypatch.setattr(horizon_job, "_daily_closes", lambda _s: closes)
    return db


def test_horizon_trigger_fires_every_hour(monkeypatch):
    s = AsyncIOScheduler(timezone="UTC")
    monkeypatch.setattr(sched_mod, "scheduler", s)
    sched_mod.setup_jobs()
    trig = s.get_job("horizon_forecast").trigger
    t = datetime(2026, 12, 28, 13, 11, tzinfo=timezone.utc)  # la notebook despierta lejos de la medianoche
    fires = []
    for _ in range(3):
        t = trig.get_next_fire_time(None, t)
        fires.append(t)
        t += timedelta(seconds=1)
    assert fires[0] - datetime(2026, 12, 28, 13, 11, tzinfo=timezone.utc) < timedelta(hours=1)
    assert fires[1] - fires[0] == fires[2] - fires[1] == timedelta(hours=1)


async def test_hourly_runs_register_once_per_utc_day(fake_db):
    day = datetime(2026, 12, 28, 0, 40, tzinfo=timezone.utc)
    first = await horizon_job.run(now=day)
    assert first > 0
    for h in range(1, 24):
        assert await horizon_job.run(now=day + timedelta(hours=h)) == 0
    assert len(fake_db.rows) == first
    assert await horizon_job.run(now=day + timedelta(days=1)) == first


async def test_late_first_run_still_registers_the_day(fake_db):
    assert await horizon_job.run(now=datetime(2026, 12, 28, 13, 40, tzinfo=timezone.utc)) > 0


async def test_startup_and_hourly_run_at_once_do_not_duplicate(fake_db):
    now = datetime(2026, 12, 28, 0, 40, tzinfo=timezone.utc)
    a, b = await asyncio.gather(horizon_job.run(now=now), horizon_job.run(now=now))
    assert sorted((a, b))[0] == 0 and len(fake_db.rows) == max(a, b)


async def test_all_horizons_of_a_symbol_go_in_one_insert(fake_db):
    await horizon_job.run(now=datetime(2026, 12, 28, 0, 40, tzinfo=timezone.utc))
    assert fake_db.inserts == len({r["symbol"] for r in fake_db.rows})

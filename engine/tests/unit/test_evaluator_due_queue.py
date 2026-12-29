"""Los pronósticos largos sin vencer no pueden tapar la cola del evaluador."""
from datetime import datetime, timedelta, timezone

from src.predictions import evaluator

NOW = datetime(2027, 1, 20, 12, 0, tzinfo=timezone.utc)


class FakeDB:
    def __init__(self, rows):
        self.rows = rows

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        out = [r for r in self.rows if all(r.get(k) == v for k, v in (filters or {}).items())]
        if order_by:
            out.sort(key=lambda r: r[order_by.lstrip("-")], reverse=order_by.startswith("-"))
        out = out[:limit]
        full = columns is None or columns == ["*"]
        return [dict(r) if full else {c: r[c] for c in columns} for r in out]


def row(i, age_h, window_h, status="pending"):
    return {"id": f"p{i}", "predicted_at": (NOW - timedelta(hours=age_h)).isoformat(),
            "eval_window_hours": window_h, "status": status, "symbol": "BTC/USDT", "context": {}}


async def _evaluated_ids(monkeypatch, rows):
    seen = []

    async def fake_one(db, pred, now):
        seen.append(pred["id"])
        return 1

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr("src.core.db.get_db", lambda: FakeDB(rows))
    monkeypatch.setattr(evaluator, "_evaluate_one", fake_one)
    monkeypatch.setattr(evaluator, "datetime", FixedDatetime)
    await evaluator.evaluate_predictions()
    return seen


async def test_long_open_forecasts_do_not_starve_short_ones(monkeypatch):
    long_open = [row(i, 24 * 40, 8760) for i in range(300)]
    rows = long_open + [row(1000, 5, 4), row(1001, 6, 4), row(1002, 1, 4), row(1003, 9, 4, "correct")]
    assert await _evaluated_ids(monkeypatch, rows) == ["p1001", "p1000"]


async def test_due_long_forecast_is_evaluated(monkeypatch):
    rows = [row(1, 24 * 31, 720), row(2, 24 * 29, 720), row(3, 24 * 9, 168)]
    assert await _evaluated_ids(monkeypatch, rows) == ["p3", "p1"]


async def test_batch_is_capped_oldest_due_first(monkeypatch):
    rows = [row(i, 5 + i, 4) for i in range(evaluator.EVAL_BATCH + 50)]
    ids = await _evaluated_ids(monkeypatch, rows)
    assert len(ids) == evaluator.EVAL_BATCH and ids[0] == f"p{len(rows) - 1}"

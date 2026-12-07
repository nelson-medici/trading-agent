import pytest

from src.learning import dynamic_rules as dr


class DB:
    def __init__(self, pms):
        self.pms, self.selects, self.sets, self.inserts = pms, [], [], []

    async def select(self, table, columns=None, filters=None, order_by=None, limit=None):
        self.selects.append((table, filters))
        if table == "trade_postmortems":
            return [p for p in self.pms if not filters or all(p.get(k) == v for k, v in filters.items())]
        return []

    async def get_config_value(self, k):
        return {}

    async def set_config_value(self, k, v):
        self.sets.append((k, v))

    async def insert(self, table, data):
        self.inserts.append((table, data))


def _pms(pool="scalper", n=8):
    sigs = [{"type": "volume_spike", "strength": "strong"}, {"type": "rsi_oversold", "strength": "strong"}]
    return [dict(pool=pool, is_win=True, signals_at_optimal=sigs, missed_signals=[],
                 entry_delay_minutes=0, pnl_improvement=0, pattern_fingerprint={}) for _ in range(n)]


async def test_suggest_mode_does_not_write_or_activate():
    db = DB(_pms())
    rules = await dr.generate_rules(db, pool="scalper")
    assert rules  # calcula
    assert db.sets == [] and db.inserts == []
    assert not any(r.active for r in rules)


async def test_apply_mode_writes_config_and_alert():
    db = DB(_pms())
    rules = await dr.generate_rules(db, pool="scalper", apply=True)
    assert any(r.active for r in rules)
    assert db.sets and db.sets[0][0] == "scalper.config"
    assert db.inserts and "[auto-learning]" in db.inserts[0][1]["title"]


async def test_only_scalper_postmortems_are_read():
    db = DB(_pms("tactical") + _pms("scalper", 2))
    rules = await dr.generate_rules(db, pool="scalper", apply=True)
    assert ("trade_postmortems", {"pool": "scalper"}) in db.selects
    assert rules == []  # solo 2 postmortems scalper -> insuficientes
    assert db.sets == []

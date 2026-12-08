"""Migraciones automáticas al arrancar: plan, baseline, transacción por migración, corte ante falla."""
import pytest

from src.core import migrations as mg


def _m(v, sql="select 1;"):
    return mg.Migration(v, f"{v}_x.sql", sql)


class FakeConn:
    def __init__(self, applied=(), fail_on=None):
        self.rows = {v: {"version": v} for v in applied}
        self.executed = []
        self.fail_on = fail_on
        self.committed = []
        self._tx = None

    async def execute(self, sql, *args):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("boom")
        if sql.startswith("insert into public.engine_schema_migrations"):
            target = self._tx if self._tx is not None else self.rows
            target[args[0]] = {"version": args[0], "baseline": "true" in sql, "checksum": args[2]}
        self.executed.append(sql)

    async def fetch(self, sql):
        return [{"checksum": None, "baseline": False, **r} for r in self.rows.values()]

    def transaction(self):
        conn = self

        class Tx:
            async def __aenter__(self):
                conn._tx = {}

            async def __aexit__(self, et, e, tb):
                if et is None:
                    conn.rows.update(conn._tx)
                    conn.committed.append(list(conn._tx))
                conn._tx = None
                return False
        return Tx()


def test_list_migrations_orders_and_filters(tmp_path):
    (tmp_path / "002_b.sql").write_text("b")
    (tmp_path / "001_a.sql").write_text("a")
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "003-bad name.sql").write_text("x")
    assert [m.name for m in mg.list_migrations(tmp_path)] == ["001_a.sql", "002_b.sql"]
    (tmp_path / "002_c.sql").write_text("c")
    with pytest.raises(ValueError):
        mg.list_migrations(tmp_path)


def test_plan_baseline_on_first_run():
    ms = [_m("019"), _m("020"), _m("021")]
    base, todo = mg.plan(ms, set(), baseline="020")
    assert [m.version for m in base] == ["019", "020"] and [m.version for m in todo] == ["021"]
    base, todo = mg.plan(ms, {"019", "020"}, baseline="020")
    assert base == [] and [m.version for m in todo] == ["021"]


@pytest.mark.asyncio
async def test_first_run_registers_baseline_without_executing_it():
    conn = FakeConn()
    res = await mg.apply_pending(conn, [_m("020", "create table old_one();"), _m("021", "create table new_one();")], "020")
    assert res["baseline"] == ["020_x.sql"] and res["applied"] == ["021_x.sql"] and res["failed"] is None
    assert not any("old_one" in s for s in conn.executed)
    assert any("new_one" in s for s in conn.executed)
    assert set(conn.rows) == {"020", "021"}


@pytest.mark.asyncio
async def test_already_applied_is_noop():
    conn = FakeConn(applied=["020", "021"])
    res = await mg.apply_pending(conn, [_m("020"), _m("021", "create table x();")], "020")
    assert res["applied"] == [] and not any("create table x" in s for s in conn.executed)


@pytest.mark.asyncio
async def test_failure_rolls_back_and_stops():
    conn = FakeConn(applied=["020"], fail_on="BAD")
    ms = [_m("020"), _m("021", "BAD sql"), _m("022", "create table later();")]
    res = await mg.apply_pending(conn, ms, "020")
    assert res["failed"]["name"] == "021_x.sql" and res["applied"] == []
    assert "021" not in conn.rows and "022" not in conn.rows
    assert not any("later" in s for s in conn.executed)


@pytest.mark.asyncio
async def test_rejects_transaction_control_and_concurrently():
    for bad in ("begin; create table a(); commit;", "create index concurrently i on t(x);"):
        conn = FakeConn(applied=["020"])
        res = await mg.apply_pending(conn, [_m("020"), _m("021", bad)], "020")
        assert res["failed"]["name"] == "021_x.sql" and "021" not in conn.rows


@pytest.mark.asyncio
async def test_no_db_url_does_nothing():
    assert await mg.run_on_startup("", None) is None


def test_real_migrations_dir_is_valid():
    ms = mg.list_migrations()
    assert ms and ms[-1].version >= "021"
    assert all(not mg._FORBIDDEN.search(m.sql) for m in ms if m.version > mg.BASELINE)


@pytest.mark.asyncio
async def test_detects_modified_applied_migration_without_rerun():
    conn = FakeConn()
    await mg.apply_pending(conn, [_m("020"), _m("021", "create table a();")], "020")
    conn.executed.clear()
    res = await mg.apply_pending(conn, [_m("020"), _m("021", "create table a(); -- editada")], "020")
    assert res["modified"] == ["021_x.sql"] and res["applied"] == []
    assert not any("create table a" in s for s in conn.executed)


@pytest.mark.asyncio
async def test_sets_local_timeouts_inside_transaction():
    conn = FakeConn(applied=["020"])
    await mg.apply_pending(conn, [_m("020"), _m("021", "create table b();")], "020")
    i = next(i for i, s in enumerate(conn.executed) if "create table b" in s)
    assert "lock_timeout" in conn.executed[i - 1]


@pytest.mark.asyncio
async def test_skips_when_not_on_main(monkeypatch):
    monkeypatch.setattr(mg, "on_validated_main", lambda: (False, "rama actual: feat/x"))
    called = []

    class DB:
        async def insert(self, t, row):
            called.append(row)
    assert await mg.run_on_startup("postgresql://x", DB()) is None
    assert called and "main" in called[0]["title"]

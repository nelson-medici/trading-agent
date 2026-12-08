"""
Migraciones automáticas de la base al arrancar el engine.

Por qué: el pedido de aprobación del conector de Supabase no se ve en la app de Nelson, y él no quiere pegar
SQL a mano (2026-12-08). Cada migración ya pasa por la compuerta del proyecto (tests al 100 % + validador
independiente) antes de llegar a main; el engine hace `git pull` al arrancar y acá aplica las que falten.

Cómo:
  - Conexión directa a Postgres con SUPABASE_DB_URL (cadena de conexión del proyecto, en engine/.env).
    Sin esa variable no hace nada: deja un aviso en el log y en alerts.
  - Registro propio en public.engine_schema_migrations (version, nombre, checksum, fecha).
  - Primera corrida: las migraciones <= BASELINE ya se aplicaron a mano/por conector; se registran como
    aplicadas SIN ejecutarlas.
  - Cada migración pendiente corre en su propia transacción junto con su fila de registro. Si una falla,
    se hace rollback, se avisa y no se sigue con las siguientes (el engine arranca igual).
  - Solo archivos NNN_nombre.sql de supabase/migrations, en orden.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import structlog

log = structlog.get_logger()

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
BASELINE = "020"          # última migración aplicada a mano antes de este mecanismo (2026-12-08)
_NAME = re.compile(r"^(\d{3})_[A-Za-z0-9_\-]+\.sql$")
# Corre dentro de una transacción: control de transacciones propio o CONCURRENTLY no se permiten
_FORBIDDEN = re.compile(r"\b(begin|commit|rollback)\s*;|\bbegin\s+(work|transaction)\b|\bstart\s+transaction\b"
                        r"|\bconcurrently\b|\bvacuum\b", re.IGNORECASE)

TRACKING_DDL = """
create table if not exists public.engine_schema_migrations (
  version     text primary key,
  name        text not null,
  checksum    text not null,
  baseline    boolean not null default false,
  applied_at  timestamptz not null default now()
);
alter table public.engine_schema_migrations enable row level security;
revoke all on public.engine_schema_migrations from anon;
"""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def list_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Migraciones NNN_*.sql ordenadas por versión. Versiones repetidas = error (no se adivina el orden)."""
    out: dict[str, Migration] = {}
    if not directory.is_dir():
        return []
    for f in sorted(directory.iterdir()):
        m = _NAME.match(f.name)
        if not m:
            continue
        v = m.group(1)
        if v in out:
            raise ValueError(f"versión de migración repetida: {v} ({out[v].name} y {f.name})")
        out[v] = Migration(v, f.name, f.read_text(encoding="utf-8"))
    return [out[v] for v in sorted(out)]


def plan(migrations: list[Migration], applied: set[str], baseline: str = BASELINE) -> tuple[list[Migration], list[Migration]]:
    """(a_registrar_como_baseline, a_ejecutar). Si no hay nada registrado, todo lo <= baseline va a baseline."""
    if not applied:
        base = [m for m in migrations if m.version <= baseline]
        todo = [m for m in migrations if m.version > baseline]
        return base, todo
    return [], [m for m in migrations if m.version not in applied]


async def apply_pending(conn, migrations: list[Migration] | None = None, baseline: str = BASELINE) -> dict:
    """Aplica lo pendiente sobre una conexión asyncpg (o compatible: execute, fetch, transaction)."""
    migrations = list_migrations() if migrations is None else migrations
    await conn.execute(TRACKING_DDL)
    rows = await conn.fetch("select version, checksum, baseline from public.engine_schema_migrations")
    applied = {r["version"] for r in rows}
    by_v = {m.version: m for m in migrations}
    modified = [by_v[r["version"]].name for r in rows
                if r["version"] in by_v and not r["baseline"] and r["checksum"] != by_v[r["version"]].checksum]
    for name in modified:
        log.warning("migration_modified_after_apply", name=name)
    base, todo = plan(migrations, applied, baseline)
    for m in base:
        await conn.execute(
            "insert into public.engine_schema_migrations (version, name, checksum, baseline) values ($1, $2, $3, true) "
            "on conflict (version) do nothing", m.version, m.name, m.checksum)
    done, failed = [], None
    for m in todo:
        if _FORBIDDEN.search(m.sql):
            failed = {"name": m.name, "error": "usa BEGIN/COMMIT/ROLLBACK o CONCURRENTLY: aplicarla a mano"}
            log.error("migration_rejected", name=m.name)
            break
        try:
            async with conn.transaction():
                await conn.execute("set local lock_timeout = '10s'; set local statement_timeout = '120s'")
                await conn.execute(m.sql)
                await conn.execute(
                    "insert into public.engine_schema_migrations (version, name, checksum) values ($1, $2, $3)",
                    m.version, m.name, m.checksum)
            done.append(m.name)
            log.info("migration_applied", name=m.name)
        except Exception as e:  # rollback automático de la transacción; no seguir con las siguientes
            failed = {"name": m.name, "error": str(e)[:500]}
            log.error("migration_failed", name=m.name, error=str(e))
            break
    return {"baseline": [m.name for m in base], "applied": done, "failed": failed, "modified": modified}


async def run_on_startup(db_url: str, db=None) -> dict | None:
    """Punto de entrada del engine. Nunca levanta excepción: el engine tiene que arrancar igual."""
    if not db_url:
        log.warning("migrations_skipped_no_db_url",
                    hint="definir SUPABASE_DB_URL en engine/.env para aplicar migraciones automáticamente")
        return None
    ok, why = on_validated_main()
    if not ok:
        log.warning("migrations_skipped_not_main", reason=why)
        await _alert(db, "warn", "Migraciones no aplicadas: el engine no está en main",
                     f"Solo se aplican migraciones validadas de main ({why}).")
        return None
    try:
        import asyncpg
        # statement_cache_size=0: compatible con el pooler de Supabase (pgbouncer)
        conn = await asyncpg.connect(db_url, statement_cache_size=0, timeout=20, command_timeout=180)
    except Exception as e:
        # solo el tipo: un DSN mal formado puede devolver un pedazo de la contraseña en el mensaje
        log.error("migrations_connect_failed", error_type=type(e).__name__)
        await _alert(db, "warn", "No se pudieron aplicar migraciones: falla la conexión a la base",
                     "Revisar SUPABASE_DB_URL en engine/.env.")
        return None
    try:
        res = await apply_pending(conn)
    except Exception as e:
        log.error("migrations_failed", error=str(e)[:300])
        await _alert(db, "warn", "Falló el registro de migraciones", str(e)[:300])
        return None
    finally:
        try:
            await conn.close()
        except Exception:
            pass
    if res["applied"]:
        await _alert(db, "info", f"Migraciones aplicadas: {', '.join(res['applied'])}", "Aplicadas al arrancar el engine.")
    if res.get("modified"):
        await _alert(db, "warn", f"Migración modificada después de aplicada: {', '.join(res['modified'])}",
                     "El archivo en git ya no coincide con lo aplicado. No se vuelve a correr: crear una migración nueva.")
    if res["failed"]:
        await _alert(db, "critical", f"Migración fallida: {res['failed']['name']}",
                     f"{res['failed']['error']} — se hizo rollback y no se aplicaron las siguientes.")
    return res


def on_validated_main(repo: Path = MIGRATIONS_DIR.parents[1]) -> tuple[bool, str]:
    """Solo main (lo que pasó la compuerta): rama actual = main y HEAD contenido en origin/main."""
    try:
        branch = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if branch != "main":
            return False, f"rama actual: {branch or 'desconocida'}"
        r = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", "HEAD", "origin/main"],
                           capture_output=True, timeout=10)
        if r.returncode != 0:
            return False, "HEAD tiene commits que no están en origin/main"
        return True, "main"
    except Exception as e:
        return False, f"no se pudo verificar git ({type(e).__name__})"


async def _alert(db, level: str, title: str, message: str) -> None:
    if db is None:
        return
    try:
        await db.insert("alerts", {"level": level, "category": "system", "title": title, "message": message,
                                   "metadata": {"source": "migrations"}})
    except Exception as e:
        log.warning("migrations_alert_failed", error=str(e)[:200])

"""
Cliente async de Supabase.

Wrapper simple sobre supabase-py que:
- Usa el service_role para bypass de RLS (engine tiene acceso completo)
- Expone métodos tipados que usamos frecuentemente
- Maneja errores de red con retries
"""
import time
from datetime import datetime, timezone
from typing import Any, Optional
from postgrest import ReturnMethod
from supabase import create_client, Client
import structlog
from src.core.config import get_env, invalidate_shared_config

log = structlog.get_logger()

# --- Egress (plan Free de Supabase: 5,5 GB/mes) -------------------------------------------------
# La tabla ohlcv se releía entera (50-1200 velas por llamada, ~3,5 M filas/día) aunque solo cambia la
# última vela. Las lecturas "últimas N velas" de un (symbol, timeframe) se sirven desde una caché en
# memoria que solo pide a la base las velas con ts >= la última conocida. Cada OHLCV_RESYNC_SEC se
# relee la ventana completa por si hubo un relleno de huecos hacia atrás.
OHLCV_COLUMNS = ("symbol", "timeframe", "ts", "open", "high", "low", "close", "volume")
OHLCV_MIN_POLL_SEC = 15.0
OHLCV_RESYNC_SEC = 6 * 3600.0
OHLCV_MAX_CACHED = 5000
OHLCV_DELTA_PAGE = 1000
# PostgREST de Supabase corta toda respuesta en 1000 filas (max_rows): la consulta directa con limit > 1000
# devuelve 1000, y la caché debe devolver exactamente lo mismo.
OHLCV_SERVER_MAX_ROWS = 1000


class DB:
    """Cliente de Supabase con métodos convenience."""

    def __init__(self):
        env = get_env()
        if not env.supabase_url or not env.supabase_service_role_key:
            raise RuntimeError(
                "SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY son obligatorios"
            )
        self.client: Client = create_client(
            env.supabase_url,
            env.supabase_service_role_key,
        )
        self._ohlcv_cache: dict[tuple[str, str], dict] = {}

    async def select(
        self,
        table: str,
        columns: Optional[list[str]] = None,
        filters: Optional[dict] = None,
        order_by: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[dict]:
        """SELECT con filtros básicos."""
        if table == "ohlcv" and _ohlcv_cacheable(columns, filters, order_by, limit):
            return self._ohlcv_recent(filters["symbol"], filters["timeframe"], int(limit), columns)
        query = self.client.table(table).select(
            "*" if columns is None else ",".join(columns)
        )
        if filters:
            for k, v in filters.items():
                query = query.eq(k, v)
        if order_by:
            desc = order_by.startswith("-")
            col = order_by.lstrip("-")
            query = query.order(col, desc=desc)
        if limit:
            query = query.limit(limit)
        result = query.execute()
        return result.data or []

    async def select_prefix(self, table: str, column: str, prefix: str, filters: Optional[dict] = None,
                            order_by: Optional[str] = None) -> list[dict]:
        """SELECT * con column LIKE 'prefix%'. Sin límite propio (el de PostgREST). Un '_' del prefijo actúa como
        comodín de un carácter: inofensivo para prefijos tipo '[core_accum]'."""
        query = self.client.table(table).select("*").like(column, prefix + "%")
        for k, v in (filters or {}).items():
            query = query.eq(k, v)
        if order_by:
            query = query.order(order_by.lstrip("-"), desc=order_by.startswith("-"))
        result = query.execute()
        return result.data or []

    async def insert(self, table: str, data: dict | list[dict]) -> dict:
        result = self.client.table(table).insert(data).execute()
        if table == "config":
            invalidate_shared_config()
        return result.data[0] if result.data else {}

    async def upsert(
        self,
        table: str,
        data: dict | list[dict],
        on_conflict: Optional[str] = None,
        ignore_duplicates: bool = False,
    ) -> list[dict]:
        """UPSERT. Con ignore_duplicates=True los conflictos se ignoran (ON CONFLICT DO NOTHING) y
        solo se devuelven las filas realmente insertadas. Sin ignore_duplicates la base NO devuelve las
        filas (return=minimal) y el resultado es []: el eco de cada upsert era egress puro (el de ohlcv
        solo, ~0,4 GB/día) y ningún llamador lo usaba."""
        kwargs: dict = {"on_conflict": on_conflict}
        if ignore_duplicates:
            kwargs["ignore_duplicates"] = True
        else:
            kwargs["returning"] = ReturnMethod.minimal
        query = self.client.table(table).upsert(data, **kwargs)
        result = query.execute()
        if table == "ohlcv":
            self._ohlcv_mark_written(data)
        elif table == "config":
            invalidate_shared_config()
        return result.data or []

    async def update(
        self,
        table: str,
        data: dict,
        filters: dict,
    ) -> list[dict]:
        query = self.client.table(table).update(data)
        for k, v in filters.items():
            query = query.eq(k, v)
        result = query.execute()
        if table == "config":
            invalidate_shared_config()
        return result.data or []

    async def delete(self, table: str, filters: dict) -> None:
        query = self.client.table(table).delete()
        for k, v in filters.items():
            query = query.eq(k, v)
        query.execute()

    async def rpc(self, function_name: str, params: Optional[dict] = None) -> Any:
        """Llamar función RPC de Postgres."""
        result = self.client.rpc(function_name, params or {}).execute()
        return result.data

    async def get_config_value(self, key: str) -> Any:
        result = await self.select("config", ["value"], {"key": key})
        return result[0]["value"] if result else None

    async def set_config_value(self, key: str, value: Any) -> None:
        await self.update("config", {"value": value}, {"key": key})


    # --- caché de velas ---------------------------------------------------------------------------
    def _ohlcv_fetch_latest(self, symbol: str, timeframe: str, n: int) -> list[dict]:
        rows = (self.client.table("ohlcv").select(",".join(OHLCV_COLUMNS[2:]))
                .eq("symbol", symbol).eq("timeframe", timeframe)
                .order("ts", desc=True).limit(n).execute().data) or []
        rows.reverse()  # ascendente
        return rows

    def _ohlcv_fetch_since(self, symbol: str, timeframe: str, ts: str) -> list[dict]:
        return (self.client.table("ohlcv").select(",".join(OHLCV_COLUMNS[2:]))
                .eq("symbol", symbol).eq("timeframe", timeframe).gte("ts", ts)
                .order("ts").limit(OHLCV_DELTA_PAGE).execute().data) or []

    def _ohlcv_recent(self, symbol: str, timeframe: str, limit: int,
                      columns: Optional[list[str]]) -> list[dict]:
        """Últimas `limit` velas, más nuevas primero (igual que order_by='-ts'), desde la caché."""
        limit = min(limit, OHLCV_SERVER_MAX_ROWS)
        now = time.monotonic()
        key = (symbol, timeframe)
        e = self._ohlcv_cache.get(key)
        full = (e is None or not e["rows"] or now - e["synced"] >= OHLCV_RESYNC_SEC
                or (len(e["rows"]) < limit and not e["complete"]))
        if not full and now - e["polled"] >= OHLCV_MIN_POLL_SEC:
            last_ts = e["rows"][-1]["ts"]
            delta = self._ohlcv_fetch_since(symbol, timeframe, last_ts)
            if len(delta) >= OHLCV_DELTA_PAGE:
                full = True  # hueco grande: más barato y seguro releer la ventana
            else:
                # la última vela conocida puede haber cambiado (vela abierta): el delta la trae de nuevo
                rows = e["rows"][:-1] + delta
                e["cap"] = max(e["cap"], limit)
                if len(rows) > e["cap"]:
                    rows = rows[-e["cap"]:]
                    e["complete"] = False
                e["rows"] = rows
                e["polled"] = now
                if len(rows) < limit and not e["complete"]:
                    full = True
        if full:
            cap = min(OHLCV_MAX_CACHED, OHLCV_SERVER_MAX_ROWS, max(limit, e["cap"] if e else 0))
            rows = self._ohlcv_fetch_latest(symbol, timeframe, cap)
            e = {"rows": rows, "complete": len(rows) < cap, "synced": now, "polled": now, "cap": cap}
            self._ohlcv_cache[key] = e
        cols = OHLCV_COLUMNS if columns is None else tuple(columns)
        out = []
        for r in reversed(e["rows"][-limit:]):
            full_row = {"symbol": symbol, "timeframe": timeframe, **r}
            out.append({c: full_row[c] for c in cols})
        return out

    def _ohlcv_mark_written(self, data: dict | list[dict]) -> None:
        """Tras escribir velas, la próxima lectura de ese (symbol, timeframe) consulta la base ya. Si se
        escribió una vela anterior a la primera en caché (relleno hacia atrás), se relee la ventana entera."""
        for r in ([data] if isinstance(data, dict) else data):
            e = self._ohlcv_cache.get((r.get("symbol"), r.get("timeframe")))
            if e is None:
                continue
            e["polled"] = float("-inf")
            if not e["rows"] or e["synced"] == float("-inf"):
                continue
            try:
                t = _ts(r["ts"])
                if t >= _ts(e["rows"][-1]["ts"]):
                    continue  # la última conocida (vela abierta) o más nueva: la trae el delta (gte)
                if t < _ts(e["rows"][0]["ts"]):
                    if e["complete"]:
                        e["synced"] = float("-inf")  # relleno hacia atrás dentro de lo que se pidió
                    continue  # si no, queda fuera de las `cap` más nuevas y no cambia lo servido
                idx = e.get("_idx")
                if idx is None or idx[0] is not e["rows"]:
                    idx = (e["rows"], {_ts(c["ts"]): c for c in e["rows"]})
                    e["_idx"] = idx
                cached = idx[1].get(t)
                # dentro de la ventana: hueco rellenado o vela corregida (Yahoo/Alpaca) → releer
                if cached is None or any(float(cached[k]) != float(r[k])
                                         for k in ("open", "high", "low", "close", "volume")):
                    e["synced"] = float("-inf")
            except (KeyError, TypeError, ValueError):
                e["synced"] = float("-inf")


def _ts(v) -> datetime:
    if isinstance(v, datetime):
        d = v
    else:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _ohlcv_cacheable(columns: Optional[list[str]], filters: Optional[dict],
                     order_by: Optional[str], limit: Optional[int]) -> bool:
    return (bool(filters) and set(filters) == {"symbol", "timeframe"} and order_by == "-ts"
            and bool(limit) and 0 < int(limit) <= OHLCV_MAX_CACHED
            and (columns is None or set(columns) <= set(OHLCV_COLUMNS)))


_db_instance: Optional[DB] = None


def get_db() -> DB:
    """Singleton del cliente DB."""
    global _db_instance
    if _db_instance is None:
        _db_instance = DB()
    return _db_instance

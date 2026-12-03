"""
Corre el postmortem sobre los trades del scalper ya cerrados que no lo tienen.

Hasta el 2-dic el postmortem crasheaba en cada trade, así que no hay ninguno guardado.
Este script los reconstruye desde las velas históricas de Binance.

Uso (desde engine/):
    poetry run python scripts/backfill_postmortems.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.core.db import get_db  # noqa: E402
from src.learning.postmortem import run_postmortem  # noqa: E402


async def main() -> None:
    db = get_db()
    trades = await db.select("scalper_trades", filters={"status": "closed"}, order_by="closed_at", limit=1000)
    done = await db.select("trade_postmortems", ["symbol", "actual_entry", "actual_exit"], {"pool": "scalper"}, limit=5000)
    seen = {(d["symbol"], round(float(d["actual_entry"]), 8), round(float(d["actual_exit"]), 8)) for d in done}

    ok = skipped = failed = 0
    for t in trades:
        key = (t["symbol"], round(float(t["entry_price"]), 8), round(float(t["exit_price"] or 0), 8))
        if key in seen:
            skipped += 1
            continue
        try:
            result = await run_postmortem(db, {**t, "pool": "scalper"})
            if result is None:
                failed += 1
                print(f"  sin velas: {t['symbol']} {t['opened_at']}")
            else:
                ok += 1
                seen.add(key)
        except Exception as e:  # keep going: one bad trade must not stop the backfill
            failed += 1
            print(f"  error: {t['symbol']} {t['opened_at']}: {e}")
        await asyncio.sleep(0.2)  # be gentle with the Binance public API
    print(f"\nPostmortems creados: {ok} · ya existían: {skipped} · sin datos/errores: {failed} · total trades: {len(trades)}")


if __name__ == "__main__":
    asyncio.run(main())

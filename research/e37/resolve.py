"""E37 · resolvedor. Para cada señal prospectiva 'ok' todavía no resuelta, simula con velas 1m de Binance y
agrega una fila final (append-only) a resolutions.jsonl, con su línea de base de entradas al azar.
Uso: python resolve.py <data_dir> <cache_dir>"""
from __future__ import annotations

import hashlib
import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import klines  # noqa: E402
import ledger  # noqa: E402
import sim  # noqa: E402

SIM_VERSION = "e37-s1"
MAX_CAPTURE_LAG_S = 2 * 3600
N_PLACEBO = 20
PLACEBO_FROM_D, PLACEBO_TO_D = 21, 7
START_ISO = "2026-12-17T15:00:00+00:00"   # inicio preregistrado de E37 (UTC)


def ts_ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def prospective(sig: dict, start_iso: str) -> tuple[bool, str]:
    if not sig.get("posted_at") or not sig.get("seen_at"):
        return False, "sin fecha"
    if sig.get("backfill"):
        return False, "backfill"
    if sig.get("msg_ev") != "new":
        return False, "edicion"  # las ediciones se reportan, se simula solo la primera versión
    if sig.get("edited_flag"):
        return False, "ya editada al capturarla"
    if ts_ms(sig["posted_at"]) < ts_ms(start_iso):
        return False, "anterior al inicio"
    lag = (ts_ms(sig["seen_at"]) - ts_ms(sig["posted_at"])) / 1000
    if lag > MAX_CAPTURE_LAG_S:
        return False, "capturada tarde"
    return True, ""


def ref_price(sig: dict) -> float:
    if sig["kind"] == "fixed":
        return (sig["entry_lo"] + sig["entry_hi"]) / 2
    return sig.get("price_ref") or sig.get("trigger") or sig["stop"]


def pick_source(sig, t0, cache):
    d0 = datetime.fromtimestamp(t0 / 1000, tz=timezone.utc).date()
    ref = ref_price(sig)
    for market, bsym, scale in klines.candidates(sig["symbol"]):
        cd, last = klines.load(market, bsym, d0, d0, cache, scale)
        if not len(cd):
            continue
        i = cd.index_at_or_after(t0)
        i = len(cd) - 1 if i is None else i
        ratio = cd.c[i] / ref
        if 0.5 <= ratio <= 2.0:
            return market, bsym, scale
    return None


def resolve_one(sig: dict, cache: str, today) -> dict | None:
    t0 = ts_ms(sig["posted_at"])
    src = pick_source(sig, t0, cache)
    d0 = datetime.fromtimestamp(t0 / 1000, tz=timezone.utc).date()
    key = {"channel": sig["channel"], "id": sig["id"], "sha": sig["sha"], "sim": SIM_VERSION}
    if src is None:
        if (today - d0).days >= 3:
            return dict(key, status="no_data", why="sin velas Binance coherentes con el precio de la señal")
        return None
    market, bsym, scale = src
    max_days = (sim.FILL_WINDOW_MIN // 1440) + (sim.TRIGGER_WINDOW_H // 24) + sim.HORIZON_MIN // 1440 + 2
    end = min(today - timedelta(days=1), d0 + timedelta(days=max_days))
    cd, _ = klines.load(market, bsym, d0, end, cache, scale)
    policies = ["P1", "P2"] if sig["kind"] == "fixed" else ["C"]
    out = dict(key, market=market, binance_symbol=bsym, scale=scale, kind=sig["kind"], side=sig["side"], symbol=sig["symbol"],
               posted_at=sig["posted_at"], policies={})
    for pol in policies:
        r = sim.simulate_fixed(sig, cd, t0, pol) if sig["kind"] == "fixed" else sim.simulate_conditional(sig, cd, t0)
        if r["status"] == "pending":
            return None
        out["policies"][pol] = r
    # línea de base: misma moneda, mismo lado, mismos niveles relativos, entrada a mercado en minutos al azar
    first = next(iter(out["policies"].values()))
    if first["status"] == "closed":
        seed = int(hashlib.sha256(f'{sig["channel"]}/{sig["id"]}/{sig["sha"]}'.encode()).hexdigest()[:12], 16)
        rng = random.Random(seed)
        p_from = d0 - timedelta(days=PLACEBO_FROM_D)
        # las entradas al azar terminan a más tardar en t0 - 7 d + 14 d: hacen falta velas hasta d0 + 8
        p_to = d0 + timedelta(days=sim.HORIZON_MIN // 1440 - PLACEBO_TO_D + 1)
        if p_to > today - timedelta(days=1):
            return None  # se espera a tener la ventana completa de la línea de base
        pcd, _ = klines.load(market, bsym, p_from, p_to, cache, scale)
        lo_t, hi_t = t0 - PLACEBO_FROM_D * 86400_000, t0 - PLACEBO_TO_D * 86400_000
        idxs = [i for i in range(len(pcd)) if lo_t <= pcd.t[i] < hi_t]
        entry_raw = first.get("entry_raw")
        maker_entry = first.get("fee_in") == sim.MAKER
        for pol in policies:
            vals = []
            if idxs and entry_raw:
                for _ in range(N_PLACEBO):
                    i = rng.choice(idxs)
                    pr = sim.placebo(sig, pcd, entry_raw, i, pol, maker_entry)
                    if pr["status"] == "closed":
                        vals.append(pr["ret"])
            out["policies"][pol]["placebo_n"] = len(vals)
            out["policies"][pol]["placebo_censored"] = N_PLACEBO - len(vals) if idxs and entry_raw else None
            out["policies"][pol]["placebo_mean"] = sum(vals) / len(vals) if vals else None
    out["status"] = "resolved"
    out["resolved_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return out


def main(argv=None) -> int:
    data_dir, cache = (argv or sys.argv[1:])[:2]
    start_iso = os.environ.get("E37_START", START_ISO)
    srows = ledger.read(os.path.join(data_dir, "signals.jsonl"))
    rpath = os.path.join(data_dir, "resolutions.jsonl")
    rrows = ledger.read(rpath)
    done = {(r["channel"], r["id"], r["sha"]) for r in rrows}
    today = datetime.now(timezone.utc).date()
    new = []
    for s in srows:
        if s.get("status") != "ok" or (s["channel"], s["id"], s["sha"]) in done:
            continue
        ok, _ = prospective(s, start_iso)
        if not ok:
            continue
        try:
            r = resolve_one(s, cache, today)
        except Exception as e:
            print(f"error {s['channel']}/{s['id']}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        if r is not None:
            new.append(r)
            done.add((s["channel"], s["id"], s["sha"]))
    ledger.append(rpath, new, rrows)
    print(json.dumps({"resolved_now": len(new), "total": len(rrows)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

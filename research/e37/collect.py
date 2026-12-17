"""E37 · recolector. Lee t.me/s/<canal> de cada canal fijado y registra, append-only:
  messages.jsonl  eventos new / edit / gone de cada mensaje (texto, hash, fecha publicada, fecha vista)
  signals.jsonl   una fila por mensaje nuevo o editado con la señal extraída
  runs.jsonl      una fila por corrida
Uso: python collect.py <data_dir> [--now ISO]  (solo lectura de Telegram; no hay login ni credenciales)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledger  # noqa: E402
import signals  # noqa: E402
import tgscrape  # noqa: E402

MAX_PAGES = 6


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def state_from(msg_rows: list[dict]) -> dict:
    """último estado conocido por (canal, id): sha, gone."""
    st: dict = {}
    for r in msg_rows:
        k = (r["channel"], r["id"])
        if r["ev"] in ("new", "edit"):
            st[k] = {"sha": r["sha"], "gone": False, "posted_at": r.get("posted_at")}
        elif r["ev"] == "gone" and k in st:
            st[k]["gone"] = True
        elif r["ev"] == "reappeared" and k in st:
            st[k]["gone"] = False
    return st


def collect_channel(handle: str, st: dict, seen_at: str, backfill: bool, fetch=tgscrape.fetch) -> tuple[list, list, dict]:
    known_ids = sorted(i for (c, i) in st if c == handle)
    last_known = known_ids[-1] if known_ids else None
    pages: list[dict] = []
    before = None
    for _ in range(MAX_PAGES):
        msgs = tgscrape.parse_page(fetch(handle, before))
        msgs = [m for m in msgs if m["channel"].lower() == handle.lower()]
        if not msgs:
            break
        pages = msgs + pages
        if last_known is None or msgs[0]["id"] <= last_known + 1:
            break
        before = msgs[0]["id"]
        time.sleep(1.0)
    ev, sig = [], []
    if not pages:
        return ev, sig, {"handle": handle, "fetched": 0}
    lo, hi = pages[0]["id"], pages[-1]["id"]
    present = {m["id"] for m in pages}
    for m in pages:
        k = (handle, m["id"])
        sha = tgscrape.text_sha(m["text"])
        prev = st.get(k)
        kind = None
        if prev is None:
            kind = "new"
        elif prev["sha"] != sha:
            kind = "edit"
        elif prev["gone"]:
            kind = "reappeared"
        if kind is None:
            continue
        row = {"ev": kind, "channel": handle, "id": m["id"], "posted_at": m["posted_at"], "seen_at": seen_at,
               "edited_flag": m["edited"], "sha": sha, "text": m["text"], "backfill": bool(backfill and prev is None)}
        ev.append(row)
        if kind in ("new", "edit"):
            p = signals.parse(m["text"])
            if p["status"] != "not_signal":
                sig.append(dict(p, channel=handle, id=m["id"], posted_at=m["posted_at"], seen_at=seen_at,
                                msg_ev=kind, sha=sha, backfill=row["backfill"], edited_flag=m["edited"]))
    for (c, i), s in st.items():
        if c == handle and lo <= i <= hi and i not in present and not s["gone"]:
            ev.append({"ev": "gone", "channel": handle, "id": i, "seen_at": seen_at, "posted_at": s.get("posted_at")})
    return ev, sig, {"handle": handle, "fetched": len(pages), "lo": lo, "hi": hi, "new_events": len(ev), "signals": len(sig)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data_dir")
    a = ap.parse_args(argv)
    d = a.data_dir
    os.makedirs(d, exist_ok=True)
    cfg = json.load(open(os.path.join(HERE, "channels.json")))
    mpath, spath, rpath = (os.path.join(d, f) for f in ("messages.jsonl", "signals.jsonl", "runs.jsonl"))
    mrows, srows = ledger.read(mpath), ledger.read(spath)
    st = state_from(mrows)
    seen_at = now_iso()
    run = {"run_at": seen_at, "channels": [], "errors": []}
    known_channels = {c for (c, _) in st}
    for ch in cfg["channels"]:
        h = ch["handle"]
        try:
            ev, sig, info = collect_channel(h, st, seen_at, backfill=h not in known_channels)
            ledger.append(mpath, ev, mrows)
            ledger.append(spath, sig, srows)
            run["channels"].append(info)
        except Exception as e:  # un canal caído no frena a los demás
            run["errors"].append(f"{h}: {type(e).__name__}: {e}"[:300])
        time.sleep(1.0)
    ledger.append(rpath, [run])
    print(json.dumps(run, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

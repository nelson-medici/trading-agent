"""Archivo append-only con cadena de hashes: cada línea guarda el hash de la anterior.
Cualquier edición o borrado posterior rompe la cadena (verify)."""
from __future__ import annotations

import hashlib
import json
import os


def _h(prev: str, payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256((prev + body).encode("utf-8")).hexdigest()


def read(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def last_hash(rows: list[dict]) -> str:
    return rows[-1]["chain"] if rows else "genesis"


def append(path: str, payloads: list[dict], rows: list[dict] | None = None) -> list[dict]:
    rows = read(path) if rows is None else rows
    prev = last_hash(rows)
    out = []
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for p in payloads:
            p = {k: v for k, v in p.items() if k != "chain"}
            prev = _h(prev, p)
            r = dict(p, chain=prev)
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
            out.append(r)
    rows.extend(out)
    return out


def verify(path: str) -> tuple[bool, int]:
    prev = "genesis"
    rows = read(path)
    for i, r in enumerate(rows):
        p = {k: v for k, v in r.items() if k != "chain"}
        prev = _h(prev, p)
        if prev != r["chain"]:
            return False, i
    return True, len(rows)

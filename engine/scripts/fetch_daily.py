"""
Descarga manual del diario (el engine ya lo hace solo cada día a las 00:50 UTC; esto es para correrlo a demanda).

Uso, desde engine/:  poetry run python scripts/fetch_daily.py [--out data/daily]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.research.daily_history import DATA_DIR, refresh_sync  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DATA_DIR))
    a = ap.parse_args()
    for sym, n in refresh_sync(Path(a.out)).items():
        print(f"{sym}: {n} días")


if __name__ == "__main__":
    main()

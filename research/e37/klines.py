"""Velas 1m de Binance desde data.binance.vision (espejo S3 público). Futuros USDT-M primero, spot después.
Los archivos diarios aparecen al día siguiente (T+1)."""
from __future__ import annotations

import csv
import io
import os
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone

BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
MARKETS = {"um": "data/futures/um/daily/klines", "spot": "data/spot/daily/klines"}


class Candles:
    """t (ms de apertura), o, h, l, c como listas paralelas, ordenadas."""

    def __init__(self, rows):
        rows = sorted(rows)
        self.t = [r[0] for r in rows]
        self.o = [r[1] for r in rows]
        self.h = [r[2] for r in rows]
        self.l = [r[3] for r in rows]
        self.c = [r[4] for r in rows]

    def __len__(self):
        return len(self.t)

    def index_at_or_after(self, t_ms: int) -> int | None:
        import bisect
        i = bisect.bisect_left(self.t, t_ms)
        return i if i < len(self.t) else None


def _parse_csv(text: str, scale: float = 1.0):
    out = []
    for row in csv.reader(io.StringIO(text)):
        if not row or not row[0].strip().isdigit():
            continue  # encabezado
        t = int(row[0])
        if t > 10**14:  # spot desde 2025 viene en microsegundos
            t //= 1000
        o, h, l, c = (float(x) / scale for x in row[1:5])
        out.append((t, o, h, l, c))
    return out


def _download(market: str, sym: str, d: date, cache: str) -> str | None:
    fn = f"{sym}-1m-{d.isoformat()}.zip"
    path = os.path.join(cache, market, sym, fn)
    miss = path + ".missing"
    if os.path.exists(path):
        with open(path, "rb") as f:
            data = f.read()
    else:
        if os.path.exists(miss) and d < (datetime.now(timezone.utc).date() - timedelta(days=3)):
            return None
        url = f"{BASE}/{MARKETS[market]}/{sym}/1m/{fn}"
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                os.makedirs(os.path.dirname(miss), exist_ok=True)
                open(miss, "w").close()
                return None
            raise
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    z = zipfile.ZipFile(io.BytesIO(data))
    return z.read(z.namelist()[0]).decode()


def load(market: str, sym: str, start: date, end: date, cache: str, scale: float = 1.0) -> tuple[Candles, date | None]:
    """Devuelve velas de [start, end] y el último día disponible (None si ninguno)."""
    rows, last = [], None
    d = start
    while d <= end:
        txt = _download(market, sym, d, cache)
        if txt is not None:
            rows += _parse_csv(txt, scale)
            last = d
        d += timedelta(days=1)
    return Candles(rows), last


def candidates(symbol: str):
    """(market, simbolo_binance, escala) a probar en orden."""
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    out = [("um", base + "USDT", 1.0), ("spot", base + "USDT", 1.0)]
    if not base.startswith("1000"):
        out.insert(1, ("um", "1000" + base + "USDT", 1000.0))
    else:
        out.append(("spot", base[4:] + "USDT", 0.001))
    return out

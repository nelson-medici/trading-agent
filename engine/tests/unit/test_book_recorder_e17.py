"""E17: funciones puras del grabador (funding, heartbeat) y de la salud del grabador."""
import json

from src.research.book_recorder import FUND_COLS, funding_rows, heartbeat_payload, write_heartbeat, HEARTBEAT_FILE
from src.research.recorder_health import assess, read_heartbeat


PREMIUM = [
    {"symbol": "BTCUSDT", "markPrice": "47000.1", "indexPrice": "46990.0", "lastFundingRate": "0.0001", "nextFundingTime": 1796688000000},
    {"symbol": "ETHUSDT", "markPrice": "1600.5", "indexPrice": "1600.0", "lastFundingRate": "-0.00005", "nextFundingTime": 1796688000000},
    {"symbol": "XYZUSDT", "markPrice": "1", "indexPrice": "1", "lastFundingRate": "0", "nextFundingTime": 0},
]


def test_funding_rows_filters_and_orders():
    rows = funding_rows(100, PREMIUM, {"BTCUSDT": "8000.5"}, ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    assert [r[1] for r in rows] == ["BTCUSDT", "ETHUSDT"]          # SOL sin premium: sin fila; XYZ no pedido
    assert len(rows[0]) == len(FUND_COLS)
    assert rows[0] == [100, "BTCUSDT", "47000.1", "46990.0", "0.0001", 1796688000000, "8000.5"]
    assert rows[1][-1] is None                                    # sin open interest → vacío


def test_funding_rows_accepts_single_dict_and_garbage():
    assert funding_rows(1, PREMIUM[0], {}, ["BTCUSDT"])[0][1] == "BTCUSDT"
    assert funding_rows(1, {"code": -1121, "msg": "x"}, {}, ["BTCUSDT"]) == []
    assert funding_rows(1, [None, "x"], {}, ["BTCUSDT"]) == []


def test_heartbeat_roundtrip(tmp_path):
    p = heartbeat_payload(1000.0, 10, 20, 3, 4, ["SOLUSDT"])
    write_heartbeat(tmp_path, p)
    assert not (tmp_path / (HEARTBEAT_FILE + ".tmp")).exists()
    got = read_heartbeat(tmp_path / HEARTBEAT_FILE)
    assert got == json.loads(json.dumps(p))
    assert got["stale_books"] == ["SOLUSDT"] and got["funding_rows"] == 4


def test_assess_states():
    assert assess(None, 1000)[0] == "missing"
    assert assess({"ts": 0}, 1000, stale_after_s=600)[0] == "stale"
    assert assess({"ts": 900, "stale_books": ["BTCUSDT"]}, 1000)[0] == "degraded"
    st, detail = assess({"ts": 990, "rows": 1234, "liquidations": 5, "funding_rows": 6, "stale_books": []}, 1000)
    assert st == "ok" and "1,234" in detail


def test_read_heartbeat_missing_or_corrupt(tmp_path):
    assert read_heartbeat(tmp_path / "nope.json") is None
    bad = tmp_path / "bad.json"; bad.write_text("{", encoding="utf-8")
    assert read_heartbeat(bad) is None

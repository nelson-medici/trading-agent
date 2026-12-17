"""E37 · reporte por canal y política. Escribe report.md y report.json en <data_dir>.
Uso: python report.py <data_dir>"""
from __future__ import annotations

import json
import math
import os
import random
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledger  # noqa: E402
from resolve import START_ISO, prospective, ts_ms  # noqa: E402

MIN_N = 30
BH_Q = 0.10
N_BOOT = 10_000


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def boot_p(xs: list[float], seed: int = 37) -> float | None:
    """p unilateral de H0: media <= 0 (bootstrap centrado)."""
    if len(xs) < 2:
        return None
    rng = random.Random(seed)
    m = statistics.fmean(xs)
    c = [x - m for x in xs]
    n = len(xs)
    cnt = sum(1 for _ in range(N_BOOT) if statistics.fmean(rng.choices(c, k=n)) >= m)
    return (cnt + 1) / (N_BOOT + 1)


def max_dd(rets: list[float]) -> float:
    eq = peak = dd = 0.0
    for r in rets:
        eq += r
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    return dd


def bh(ps: dict, q: float) -> dict:
    items = sorted((p, k) for k, p in ps.items() if p is not None)
    m = len(items)
    passed, kmax = {}, 0
    for i, (p, k) in enumerate(items, 1):
        if p <= q * i / m:
            kmax = i
    for i, (p, k) in enumerate(items, 1):
        passed[k] = i <= kmax
    return passed


def build(data_dir: str, start_iso: str) -> dict:
    cfg = json.load(open(os.path.join(HERE, "channels.json")))
    msgs = ledger.read(os.path.join(data_dir, "messages.jsonl"))
    sigs = ledger.read(os.path.join(data_dir, "signals.jsonl"))
    res = ledger.read(os.path.join(data_dir, "resolutions.jsonl"))
    runs = ledger.read(os.path.join(data_dir, "runs.jsonl"))
    out = {"generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "start": start_iso,
           "runs": len(runs), "last_run": runs[-1]["run_at"] if runs else None,
           "chains_ok": {f: ledger.verify(os.path.join(data_dir, f))[0] for f in
                         ("messages.jsonl", "signals.jsonl", "resolutions.jsonl", "runs.jsonl")},
           "channels": {}}
    tests = {}
    for ch in cfg["channels"]:
        h = ch["handle"]
        m_new = [m for m in msgs if m["channel"] == h and m["ev"] == "new" and not m.get("backfill")
                 and ts_ms(m["posted_at"]) >= ts_ms(start_iso)]
        lags = [(ts_ms(m["seen_at"]) - ts_ms(m["posted_at"])) / 60000 for m in m_new]
        gone = sum(1 for m in msgs if m["channel"] == h and m["ev"] == "gone")
        edits = sum(1 for m in msgs if m["channel"] == h and m["ev"] == "edit")
        ss = [s for s in sigs if s["channel"] == h and not s.get("backfill") and ts_ms(s["posted_at"]) >= ts_ms(start_iso)]
        st = Counter(s["status"] for s in ss if s.get("msg_ev") == "new")
        pros = [s for s in ss if s["status"] == "ok" and prospective(s, start_iso)[0]]
        late = sum(1 for s in ss if s["status"] == "ok" and prospective(s, start_iso)[1] == "capturada tarde")
        gone_sig = sum(1 for m in msgs if m["channel"] == h and m["ev"] == "gone" and
                       any(s["channel"] == h and s["id"] == m["id"] and s["status"] == "ok" for s in sigs))
        rr = [r for r in res if r["channel"] == h and r.get("status") == "resolved"]
        info = {"name": ch["name"], "messages": len(m_new), "capture_lag_median_min": statistics.median(lags) if lags else None,
                "edits": edits, "deleted": gone, "deleted_signals": gone_sig, "parse": dict(st),
                "prospective_signals": len(pros), "late_captured": late, "no_data": sum(1 for r in res if r["channel"] == h and r.get("status") == "no_data"),
                "policies": {}}
        pols = sorted({p for r in rr for p in r["policies"]})
        for pol in pols:
            rs = [r["policies"][pol] for r in rr if pol in r["policies"]]
            closed = sorted([x for x in rs if x["status"] == "closed"], key=lambda x: x["exit_t"])
            rets = [x["ret"] for x in closed]
            exc = [x["ret"] - x["placebo_mean"] for x in closed if x.get("placebo_mean") is not None]
            n = len(rets)
            wins = sum(1 for x in closed if x["tp1_hit"])
            gp = sum(r for r in rets if r > 0)
            gl = -sum(r for r in rets if r < 0)
            d = {"n": n, "attempted": len(rs), "fill_rate": n / len(rs) if rs else None,
                 "hit_tp1": wins / n if n else None, "hit_ci": wilson(wins, n),
                 "ev_net_pct": 100 * statistics.fmean(rets) if rets else None,
                 "pf": (gp / gl) if gl > 0 else (None if not rets else float("inf")),
                 "max_dd_pct_units": 100 * max_dd(rets) if rets else None,
                 "placebo_ev_pct": 100 * statistics.fmean([x["placebo_mean"] for x in closed if x.get("placebo_mean") is not None]) if exc else None,
                 "excess_pct": 100 * statistics.fmean(exc) if exc else None,
                 "p_ev": boot_p(rets), "p_excess": boot_p(exc)}
            info["policies"][pol] = d
            if n >= MIN_N:
                tests[(h, pol, "ev")] = d["p_ev"]
                tests[(h, pol, "excess")] = d["p_excess"]
        out["channels"][h] = info
    passed = bh(tests, BH_Q)
    for h, info in out["channels"].items():
        for pol, d in info["policies"].items():
            ok_n = d["n"] >= MIN_N
            d["verdict"] = ("inconcluso (n<30)" if not ok_n else
                            "PASA" if (d["ev_net_pct"] > 0 and (d["pf"] or 0) > 1.1 and (d["excess_pct"] or 0) > 0
                                       and passed.get((h, pol, "ev")) and passed.get((h, pol, "excess"))) else "NO PASA")
    return out


def fmt(x, nd=2, pct=False):
    if x is None:
        return "–"
    if isinstance(x, float) and math.isinf(x):
        return "∞"
    return f"{x:.{nd}f}" + (" %" if pct else "")


def to_md(r: dict) -> str:
    L = [f"# E37 · auditoría prospectiva de canales · {r['generated_at']}", "",
         f"Inicio del registro: {r['start']} · corridas del recolector: {r['runs']} (última {r['last_run']}) · "
         f"cadenas de hash íntegras: {all(r['chains_ok'].values())}", "",
         "| canal | msgs | demora captura (min, mediana) | editados | borrados (señales) | señales ok / sin parsear / no operables / anuncios de resultado / señales ocultas VIP | prospectivas | sin datos |",
         "|---|---|---|---|---|---|---|---|"]
    for h, c in r["channels"].items():
        p = c["parse"]
        L.append(f"| {c['name']} | {c['messages']} | {fmt(c['capture_lag_median_min'], 0)} | {c['edits']} | {c['deleted']} ({c['deleted_signals']}) | "
                 f"{p.get('ok', 0)} / {p.get('unparsed', 0)} / {p.get('untradeable', 0)} / {p.get('result_claim', 0)} / {p.get('hidden_signal', 0)} | {c['prospective_signals']} | {c['no_data']} |")
    L += ["", "| canal | política | n | llenado | acierto TP1 (IC 95 %) | EV neto/trade | PF | DD máx (suma %) | EV azar | exceso | p EV | p exceso | veredicto |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for h, c in r["channels"].items():
        for pol, d in c["policies"].items():
            ci = d["hit_ci"]
            L.append(f"| {c['name']} | {pol} | {d['n']} | {fmt(d['fill_rate'] and 100 * d['fill_rate'], 0, True)} | "
                     f"{fmt(d['hit_tp1'] and 100 * d['hit_tp1'], 0, True)} ({fmt(ci[0] and 100 * ci[0], 0)}–{fmt(ci[1] and 100 * ci[1], 0)}) | "
                     f"{fmt(d['ev_net_pct'], 3, True)} | {fmt(d['pf'])} | {fmt(d['max_dd_pct_units'], 1)} | {fmt(d['placebo_ev_pct'], 3, True)} | "
                     f"{fmt(d['excess_pct'], 3, True)} | {fmt(d['p_ev'], 3)} | {fmt(d['p_excess'], 3)} | {d['verdict']} |")
    L += ["", "Políticas: P1 = todo sale en TP1; P2 = partes iguales en cada objetivo con el stop original; C = setup condicional "
          "(gatillo por cierre 1h, salida en el objetivo, stop por cierre en la temporalidad que dice el canal). Retornos sin "
          "apalancamiento, netos de comisiones (taker 0,05 %, maker 0,02 %), slippage y funding. Ver preregistro E37."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    data_dir = (argv or sys.argv[1:])[0]
    r = build(data_dir, os.environ.get("E37_START", START_ISO))
    with open(os.path.join(data_dir, "report.json"), "w") as f:
        json.dump(r, f, ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(data_dir, "report.md"), "w") as f:
        f.write(to_md(r))
    print(to_md(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

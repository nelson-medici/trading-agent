"""E39: S3a y S5d de E33 con control de volatilidad (prereg engine/docs/prereg-e39-*.md).
Uso: python e39.py DATOS dev|hold bt.py SALIDA [B|A,B]. Reusa el simulador de E33 sin tocarlo (todo lo anterior a la lista ST)."""
import sys, json, numpy as np, pandas as pd
data, win, bt, out = sys.argv[1:5]
only = sys.argv[5].split(",") if len(sys.argv) > 5 else ["A", "B"]
src = open(bt).read(); src = src[:src.index("\nST=[")]
sys.argv = [bt, data, win]
g = {}; exec(compile(src, bt, "exec"), g)
SP, sim, boot, S3a, S5d, S5, B_btc = (g[k] for k in ("SP", "sim", "boot", "S3a", "S5d", "S5", "B_btc"))
W = g["W"]; first = g["first"]; mon = g["mon"]; TV = 0.40
def sigma(t, w):
    cs = [i[1] for i in w]; x = np.array(list(w.values()))
    R = SP[cs].loc[:t].pct_change(fill_method=None).iloc[-60:].fillna(0)     # misma convención que voltarget() de E33
    return float(np.sqrt(x @ np.atleast_2d(R.cov().values) @ x * 365))
def vt(fn):
    def f(t):
        w = fn(t)
        if not w: return w
        s = sigma(t, w); k = min(1.0, TV / s) if s > 0 else 0.0
        return {i: x * k for i, x in w.items()}
    return f
fm = first(mon)
runs = [("B0_BTC", B_btc, first(lambda t: False)), ("S5b_champion", S5(100), lambda t: True)]
if win == "dev": runs += [("S3a_repro", S3a, fm), ("S5d_repro", S5d, fm)]
runs += [(n, vt(fn), fm) for k, n, fn in (("A", "E39-A", S3a), ("B", "E39-B", S5d)) if k in only]
res = {n: sim(fn, rb, n, lambda i: i) for n, fn, rb in runs}
champ = res["S5b_champion"]["r"]; rows = []
for n, z in res.items():
    r = z["r"]; y = len(r) / 365; p, ci = boot(r) if n != "B0_BTC" else (np.nan, [np.nan] * 2)
    if n.startswith("E39"):
        pd_, cid = boot(r - champ)      # descriptivo: exceso diario sobre el Champion
    else: pd_, cid = np.nan, [np.nan] * 2
    rows.append(dict(id=n, V=round(z["V"], 1), CAGR=round(((z["V"] / 100) ** (1 / y) - 1) * 100, 1), sharpe=round(r.mean() / r.std() * 365 ** .5, 2),
        DD=round(z["dd"] * 100, 1), n=z["n"], acierto=round(z["wr"] * 100, 1), EV=round(z["ev"], 2), PF=round(z["pf"], 2),
        dias_expuesto=round(float((r != 0).mean()) * 100, 1), expo=round(z["expo"], 2), bp=round(r.mean() * 1e4, 2), ic=[round(c * 1e4, 1) for c in ci], p=round(p, 4),
        corr_champ=round(float(np.corrcoef(r, champ)[0, 1]), 2), exceso_bp=round((r - champ).mean() * 1e4, 2), ic_exc=[round(c * 1e4, 1) for c in cid], p_exc=round(pd_, 4)))
o = pd.DataFrame(rows); pd.set_option("display.width", 260, "display.max_columns", 40); print(o.to_string()); o.to_csv(out, index=False)
pd.DataFrame({n: z["r"] for n, z in res.items()}, index=pd.date_range(*W)).to_csv(out.replace(".csv", "_daily.csv"))

import sys, numpy as np, pandas as pd
data, bt = sys.argv[1:3]
d = pd.read_csv("summary_holdout_daily.csv", index_col=0, parse_dates=True)
src = open(bt).read(); src = src[:src.index("\nST=[")]; sys.argv = [bt, data, "hold"]
g = {}; exec(compile(src, bt, "exec"), g); boot = g["boot"]
b, c = d["E39-B"], d["S5b_champion"]
print("p por semilla", [round(boot(b.values, 2000, 10, s)[0], 3) for s in range(2, 8)])
yr = lambda s: ((1 + s).groupby(s.index.year).prod() - 1).mul(100).round(1).to_dict()
print("por año B", yr(b)); print("S5b", yr(c)); print("BTC", yr(d["B0_BTC"]))
SP = g["SP"]
def sig(t):
    w = g["S5d"](t)
    if not w: return w
    (k, a), = w; s = SP[a].loc[:t].pct_change(fill_method=None).iloc[-60:].fillna(0).std() * 365 ** .5
    return {(k, a): min(1.0, .4 / s)}
fm = g["first"](g["mon"])
eps = {}
def show(n, z): 
    r = z["r"]; print(n, "V", round(z["V"], 1), "DD", round(z["dd"] * 100, 1), "Sharpe", round(r.mean() / r.std() * 365 ** .5, 2), "n", z["n"], "PF", round(z["pf"], 2), "EV", round(z["ev"], 2), "p", boot(r, 2000)[0])
show("repro", g["sim"](sig, fm, "r"))
lag = lambda t: sig(t - pd.Timedelta(days=1)); show("retraso 1 d", g["sim"](lag, g["first"](lambda t: t.dayofweek == 1), "l"))
g["FEE"]["S"] = .002; show("comision x2", g["sim"](sig, fm, "c"))
# concentración: rendimiento log por tramo expuesto
e = (b != 0); seg = (e != e.shift()).cumsum()[e]; L = np.log1p(b[e]).groupby(seg).sum().sort_values(ascending=False)
print("tramos", len(L), "mejores 3 log", L.head(3).round(3).to_dict(), "suma", round(L.sum(), 3), "sin el mejor", round(L.sum() - L.iloc[0], 3))

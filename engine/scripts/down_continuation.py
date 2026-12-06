"""E10 — continuación bajista tras día anormal (preregistrado 2026-12-06, solo desarrollo < 2025-07-01).
Evento: retorno diario z <= -2.5 (z sobre media/σ de 60 días previos, sin incluir el día).
Variante A: cualquier régimen. Variante B: solo si EMA20 < EMA50 al cierre del día del evento.
Entrada short a la apertura de d+1. Triple barrera H=7 días: target = entrada*(1-b), stop = entrada*(1+b),
b = 1.5 * σ60 * sqrt(7). Timeout -> cierre del día d+7. Costo 0.20 % ida y vuelta.
Éxito = toca target antes que stop. Bonferroni por 2 variantes (alpha 0.025). Base: tasa de target de
shorts en días aleatorios (todos los días del universo) con las mismas barreras.
"""
import sys, math, json
import pandas as pd, numpy as np
D = sys.argv[1]
DEV_END = "2025-06-30"
SYMS = ["BTC","ETH","SOL","XRP","DOGE","BNB"]
H, K, COST = 7, 1.5, 0.002

def wilson(k, n, z=1.96):
    if n == 0: return (float('nan'),)*2
    p = k/n; den = 1+z*z/n; c = (p+z*z/(2*n))/den; h = z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return c-h, c+h

def run(df):
    df = df.loc[:DEV_END].copy()
    r = df.Close.pct_change()
    mu = r.shift(1).rolling(60).mean(); sd = r.shift(1).rolling(60).std()
    df["z"] = (r-mu)/sd; df["sd"] = sd
    df["bear"] = df.Close.ewm(span=20, adjust=False).mean() < df.Close.ewm(span=50, adjust=False).mean()
    out = []
    idx = df.index
    for i in range(60, len(df)-H-1):
        e = df.Open.iloc[i+1]; b = K*df.sd.iloc[i]*math.sqrt(H)
        if not np.isfinite(b) or b <= 0: continue
        tgt, stp = e*(1-b), e*(1+b); res = None
        for j in range(i+1, i+1+H):
            hi, lo = df.High.iloc[j], df.Low.iloc[j]
            if hi >= stp: res = ("stop", -b); break   # conservador: stop primero si ambos
            if lo <= tgt: res = ("target", b); break
        if res is None:
            x = df.Close.iloc[i+H]; res = ("timeout", (e-x)/e)
        out.append(dict(date=idx[i], z=df.z.iloc[i], bear=bool(df.bear.iloc[i]), res=res[0], ret=res[1]-COST))
    return pd.DataFrame(out)

allr = []
for s in SYMS:
    t = run(pd.read_pickle(f"{D}/{s}-USD_1d.pkl")); t["sym"] = s; allr.append(t)
T = pd.concat(allr)
def summ(x, name):
    n = len(x); k = int((x.res=="target").sum()); lo, hi = wilson(k, n)
    m = x.ret.mean() if n else float('nan')
    bs = [x.ret.sample(n, replace=True).mean() for _ in range(2000)] if n else [0]
    return dict(name=name, n=n, prec=round(k/n,3) if n else None, wilson=[round(lo,3), round(hi,3)],
                ev_net_pct=round(100*m,2), ev_ci95=[round(100*np.percentile(bs,2.5),2), round(100*np.percentile(bs,97.5),2)],
                p_ev_le0=round(float(np.mean(np.array(bs)<=0)),4),
                stops=int((x.res=="stop").sum()), timeouts=int((x.res=="timeout").sum()),
                cov=round(n/len(T),4))
np.random.seed(7)
rows = [summ(T, "base: short todos los días"),
        summ(T[T.bear], "base: short todos los días bajistas"),
        summ(T[T.z<=-2.5], "A: z<=-2.5 cualquier régimen"),
        summ(T[(T.z<=-2.5)&T.bear], "B: z<=-2.5 y EMA20<EMA50")]
print(json.dumps(rows, indent=1, default=str))
print("rango dev:", T.date.min().date(), "->", T.date.max().date())
for s in SYMS:
    x = T[(T.z<=-2.5)&T.bear&(T.sym==s)]
    print(s, len(x), round(100*x.ret.mean(),2) if len(x) else None)

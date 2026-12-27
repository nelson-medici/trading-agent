import sys,numpy as np,pandas as pd
r=pd.read_csv("hold_neto_daily.csv",index_col=0)["E39-B"].values; x=r-r.mean(); n=len(r); out=[]
for s in range(1,9):
    g=np.random.default_rng(100+s); B=5000; i=g.integers(n,size=B); m=np.zeros(B)
    for _ in range(n):
        m+=x[i]; i=np.where(g.random(B)<.1,g.integers(n,size=B),(i+1)%n)
    out.append(round(float((m/n>=r.mean()).mean()),4))
print(out,"media 40000 réplicas",round(np.mean(out),4))

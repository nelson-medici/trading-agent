"""E11 — Mapa de estados de mercado (preregistro 2026-12-06). Solo desarrollo <= 2025-06-30.
Idea: no buscar UNA señal que funcione siempre, sino aprender QUÉ posición tomar en CADA estado.
Estado diario (solo info hasta el cierre de d):
  T = tendencia: EMA20>EMA50 (up) / no (down)
  V = volatilidad: percentil de σ20 en ventana 365d previa: baja <33 / media / alta >66
  D = drawdown desde máximo 365d: >-15% / -15..-40% / <-40%
  M = momentum corto: retorno 7d > 0 / <= 0
=> 36 estados. Posición en d+1 (close-to-close d->d+1).
Entrenamiento 2015-01-01..2020-12-31: por estado, media y t del retorno diario siguiente (pool de 6 cripto).
Política: long si t >= +2, short si t <= -2, flat si no. Costo 0.10% por lado al cambiar de posición.
Test (fuera de muestra, dentro de dev): 2021-01-01..2025-06-30. Una sola corrida.
Baselines: comprar y mantener, EMA20/50 solo largo, cash.
Aceptación: Sharpe test > max(B&H, EMA) y retorno medio diario > 0 con IC95 bootstrap por bloques (20d) sin 0.
"""
import sys, numpy as np, pandas as pd
D=sys.argv[1]; SYMS=["BTC","ETH","SOL","XRP","DOGE","BNB"]; COST=0.001
TR=("2015-01-01","2020-12-31"); TE=("2021-01-01","2025-06-30")
frames=[]
for s in SYMS:
    df=pd.read_pickle(f"{D}/{s}-USD_1d.pkl").loc[:"2025-06-30"]
    c=df.Close; r=c.pct_change()
    up=c.ewm(span=20,adjust=False).mean()>c.ewm(span=50,adjust=False).mean()
    sd=r.rolling(20).std(); pct=sd.rolling(365,min_periods=200).rank(pct=True)
    v=np.select([pct<1/3,pct>2/3],[0,2],1)
    dd=c/c.rolling(365,min_periods=200).max()-1
    d=np.select([dd>-0.15,dd<-0.40],[0,2],1)
    m=(c.pct_change(7)>0)
    st=pd.Series([f"T{int(a)}V{b}D{e}M{int(f)}" for a,b,e,f in zip(up,v,d,m)],index=c.index)
    f=pd.DataFrame({"sym":s,"state":st,"fwd":r.shift(-1),"ok":pct.notna()&dd.notna(),"up":up})
    frames.append(f[f.ok])
A=pd.concat(frames).sort_index()
tr=A.loc[TR[0]:TR[1]].dropna(subset=["fwd"])
g=tr.groupby("state").fwd.agg(["mean","std","count"]); g["t"]=g["mean"]/(g["std"]/np.sqrt(g["count"]))
pol=np.where(g.t>=2,1,np.where(g.t<=-2,-1,0)); pmap=dict(zip(g.index,pol))
print("estados entrenados:",len(g),"| long:",int((pol==1).sum()),"short:",int((pol==-1).sum()),"flat:",int((pol==0).sum()))
print(g.assign(pos=pol).sort_values("t")[["count","mean","t","pos"]].round(4).to_string())
te=A.loc[TE[0]:TE[1]].dropna(subset=["fwd"]).copy()
def pnl(pos_col):
    out=[]
    for s,x in te.groupby("sym"):
        p=x[pos_col]; cost=COST*p.diff().abs().fillna(p.abs())
        out.append((p*x.fwd-cost).rename(s))
    return pd.concat(out,axis=1).mean(axis=1)  # equiponderado
te["pol"]=te.state.map(pmap).fillna(0); te["bh"]=1.0; te["ema"]=te.up.astype(float)
res={}
for k,name in [("pol","Mapa de estados"),("bh","Comprar y mantener"),("ema","EMA20/50 largo")]:
    d=pnl(k); eq=(1+d).cumprod(); mdd=(eq/eq.cummax()-1).min()
    # block bootstrap 20d
    arr=d.values; n=len(arr); B=20; rng=np.random.default_rng(1); means=[]
    for _ in range(2000):
        idx=np.concatenate([np.arange(i,min(i+B,n)) for i in rng.integers(0,n,n//B+1)])[:n]; means.append(arr[idx].mean())
    res[name]=dict(ret_total=f"{eq.iloc[-1]-1:+.0%}",sharpe=round(d.mean()/d.std()*np.sqrt(365),2),maxdd=f"{mdd:.0%}",
                   ic95_diario=[f"{np.percentile(means,2.5)*100:+.3f}%",f"{np.percentile(means,97.5)*100:+.3f}%"],
                   expo=f"{te[k].abs().mean():.0%}" )
print(pd.DataFrame(res).T.to_string())

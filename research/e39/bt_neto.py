import sys, glob, os, numpy as np, pandas as pd
D=sys.argv[1]; WIN=sys.argv[2]  # dev|hold
W={"dev":("2020-01-01","2023-06-30"),"hold":("2023-07-01","2026-12-14")}[WIN]
ONLY=sys.argv[3].split(",") if len(sys.argv)>3 else None
coins="BTC ETH BNB XRP ADA LTC BCH EOS TRX XLM LINK ETC NEO ATOM XTZ DOGE VET ONT IOTA ZEC DASH QTUM ALGO MATIC".split()
def load(c,kinds):
    rows=[]
    for k in kinds:
        f=f"{D}/{c}_{k}.csv"
        if not os.path.exists(f): continue
        for line in open(f):
            p=line.split(",")
            if not p[0][:1].isdigit(): continue
            t=int(p[0]); t=t//1000 if t>1e14 else t
            rows.append((pd.Timestamp(t,unit="ms").normalize(),float(p[4])))
    if not rows: return None
    s=pd.Series(dict(rows)).sort_index(); return s
def loadf(c):
    f=f"{D}/{c}_fund.csv"; rows=[]
    for line in open(f):
        p=line.split(",")
        if not p[0][:1].isdigit(): continue
        t=int(p[0]); t=t//1000 if t>1e14 else t
        rows.append((pd.Timestamp(t,unit="ms").normalize(),float(p[-1])))
    if not rows: return None
    return pd.DataFrame(rows,columns=["d","r"]).groupby("d").r.sum()
idx=pd.date_range("2019-08-01","2026-12-14")
SP=pd.DataFrame({c:load(c,["spot","spotd"]) for c in coins}).reindex(idx)
PP=pd.DataFrame({c:load(c,["perp","perpd"]) for c in coins}).reindex(idx)
FD=pd.DataFrame({c:loadf(c) for c in coins}).reindex(idx)
# availability: price present that day; don't ffill across long gaps
SR=SP.pct_change(fill_method=None); PR=PP.pct_change(fill_method=None)
def slip(c): return 0.0002 if c in("BTC","ETH") else 0.0005
FEE={"S":0.001,"P":0.0005}
# --- signals (use data up to t) ---
def tsm(P):
    s=sum(np.sign(P/P.shift(L)-1) for L in (20,60,120))/3
    return s.where(P.shift(120).notna())
def vol(P,n=30): return P.pct_change(fill_method=None).rolling(n).std()*np.sqrt(365)
def sim(targets_fn, rebal_days, name, inst_key=lambda i:i[1]):
    s,e=pd.Timestamp(W[0]),pd.Timestamp(W[1]); days=pd.date_range(s,e)
    V=100.0; pos={}  # inst -> notional (signed)
    ep={}; eps=[]; rets=[]; expo=[]
    def close_ep(k):
        if k in ep: eps.append(ep.pop(k))
    for t in days:
        # 1) apply returns of day t on positions held from t-1
        pnl=0.0
        for i,n in list(pos.items()):
            kind,c=i; R=(SR if kind=="S" else PR).at[t,c]
            if np.isnan(R):  # unavailable -> forced close at last price
                del pos[i]; close_ep(inst_key(i)) if not any(inst_key(j)==inst_key(i) for j in pos) else None; continue
            g=n*R
            if kind=="P":
                f=FD.at[t,c]; f=0 if np.isnan(f) else f
                g+= -n*f   # long pays positive funding, short receives
            pos[i]=n*(1+R); pnl+=g; ep.setdefault(inst_key(i),0.0); ep[inst_key(i)]+=g
        V0=V; V+=pnl; rets.append(pnl/V0 if V0>0 else 0)
        # 2) rebalance at close t
        if rebal_days(t):
            tg=targets_fn(t)  # dict inst->weight
            for i in set(pos)|set(tg):
                cur=pos.get(i,0.0); tgt=tg.get(i,0.0)*V; d=tgt-cur
                if abs(d)<1e-9: continue
                if tgt==0 or np.sign(tgt)!=np.sign(cur) and cur!=0:
                    pass
                elif abs(d)<5 or abs(d)<0.2*abs(tgt): continue
                if tgt!=0 and abs(tgt)<5: tgt=0; d=-cur
                if abs(d)<1e-9: continue
                cost=abs(d)*(FEE[i[0]]+slip(i[1])); V-=cost
                k=inst_key(i)
                if cur==0 or (tgt!=0 and np.sign(tgt)!=np.sign(cur)):
                    if cur!=0: close_ep(k)
                    ep.setdefault(k,0.0)
                ep[k]=ep.get(k,0.0)-cost
                if tgt==0: pos.pop(i,None)
                else: pos[i]=tgt
                if tgt==0 and not any(inst_key(j)==k for j in pos): close_ep(k)
        rets[-1]=V/V0-1 if V0>0 else 0   # W52: retorno NETO del día (E33 dejaba los costos del rebalanceo fuera de r)
        expo.append(sum(abs(n) for n in pos.values())/V if V>0 else 0)
    open_eps=list(ep.values())
    r=np.array(rets); eq=100*np.cumprod(1+r); dd=(eq/np.maximum.accumulate(eq)-1).min()
    allep=np.array(eps+open_eps)
    w=allep[allep>0].sum(); l=-allep[allep<0].sum()
    return dict(name=name,r=r,V=V,dd=dd,n=len(allep),wr=(allep>0).mean() if len(allep) else np.nan,
                ev=allep.mean() if len(allep) else np.nan,pf=w/l if l>0 else np.inf,expo=np.mean(expo),closed=len(eps))
def boot(r,B=5000,bl=10,seed=1):
    rng=np.random.default_rng(seed); n=len(r); x=r-r.mean(); m=np.empty(B); mo=np.empty(B)
    for b in range(B):
        idx=np.empty(n,int); i=rng.integers(n)
        for j in range(n):
            idx[j]=i; i= rng.integers(n) if rng.random()<1/bl else (i+1)%n
        m[b]=x[idx].mean(); mo[b]=r[idx].mean()
    return (m>=r.mean()).mean(), np.percentile(mo,[2.5,97.5])
# ---------- strategies ----------
TS_S=tsm(SP); TS_P=tsm(PP); VS=vol(SP); VP=vol(PP)
mon=lambda t:t.dayofweek==0; daily=lambda t:True
def voltarget(t,sig,P,kind,tv=0.40):
    sig=sig.loc[t].dropna(); sig=sig[sig!=0]
    if sig.empty: return {}
    v=(VS if kind=="S" else VP).loc[t,sig.index].replace(0,np.nan).dropna(); sig=sig[v.index]
    raw=sig/v
    R=P[sig.index].loc[:t].pct_change(fill_method=None).iloc[-60:].fillna(0)
    pv=np.sqrt(raw.values@R.cov().values@raw.values*365)
    k=tv/pv if pv>0 else 0; w=raw*k
    g=w.abs().sum(); w=w/g if g>1 else w
    return {(kind,c):x for c,x in w.items()}
def S1a(t): return voltarget(t,TS_S.clip(lower=0),SP,"S")
def S1b(t): return voltarget(t,TS_S[["BTC","ETH"]].clip(lower=0),SP,"S")
def S2(t):  return voltarget(t,TS_P,PP,"P")
R28S=SP/SP.shift(28)-1; R28P=PP/PP.shift(28)-1
SMA=lambda n:SP.BTC.rolling(n).mean()
def S3a(t):
    if not SP.BTC[t]>SMA(100)[t]: return {}
    r=R28S.loc[t].dropna(); top=r.nlargest(5).index
    return {("S",c):0.2 for c in top}
def S3b(t):
    r=R28P.loc[t].dropna()
    if len(r)<10: return {}
    d={("P",c):0.1 for c in r.nlargest(5).index}; d.update({("P",c):-0.1 for c in r.nsmallest(5).index}); return d
F3=FD.rolling(3,min_periods=3).sum()/9
carry_on=set()
def S4(t):
    f=F3.loc[t]
    for c in list(carry_on):
        if not (f[c]>=0) or np.isnan(SP.at[t,c]) or np.isnan(PP.at[t,c]): carry_on.discard(c)
    cand=f[(f>0.0001)].drop(list(carry_on),errors="ignore").dropna().sort_values(ascending=False)
    for c in cand.index:
        if len(carry_on)>=5: break
        if not np.isnan(SP.at[t,c]) and not np.isnan(PP.at[t,c]): carry_on.add(c)
    d={}
    for c in carry_on: d[("S",c)]=0.1; d[("P",c)]=-0.1
    return d
def S5(n):
    m=SMA(n)
    return lambda t: {("S","BTC"):1.0} if SP.BTC[t]>m[t] else {}
SM100E=SP.ETH.rolling(100).mean(); R30=SP/SP.shift(30)-1
def S5d(t):
    best=max(["BTC","ETH"],key=lambda c:R30.at[t,c]); ok=R30.at[t,best]>0 and SP.at[t,best]>(SMA(100)[t] if best=="BTC" else SM100E[t])
    return {("S",best):1.0} if ok else {}
def B_btc(t): return {("S","BTC"):1.0}
def B_ew(t):
    a=SP.loc[t].dropna().index; a=[c for c in a if not np.isnan(SP.shift(120).at[t,c])]; return {("S",c):1/len(a) for c in a}
monthly=lambda t:t.day==1 or t==pd.Timestamp(W[0])
first=lambda f: (lambda t: t==pd.Timestamp(W[0]) or f(t))
ST=[("B0_BTC_hold",B_btc,first(lambda t:False)),("B0_EW_mensual",B_ew,monthly),
    ("S1a_TSMOM_largo",S1a,first(mon)),("S1b_TSMOM_BTCETH",S1b,first(mon)),("S2_TSMOM_LS_perps",S2,first(mon)),
    ("S3a_XSMOM_filtro",S3a,first(mon)),("S3b_XSMOM_neutral",S3b,first(mon)),("S4_carry",S4,daily),
    ("S5a_BTC_SMA50",S5(50),daily),("S5b_BTC_SMA100",S5(100),daily),("S5c_BTC_SMA200",S5(200),daily),("S5d_rot_BTCETH",S5d,first(mon))]
out=[]
for name,fn,rb in ST:
    if ONLY and name not in ONLY: continue
    key=(lambda i:i[1]) if name=="S4_carry" else (lambda i:i)
    carry_on.clear()
    res=sim(fn,rb,name,key); r=res["r"]
    p,ci=boot(r) if not name.startswith("B0") else (np.nan,[np.nan,np.nan])
    yrs=len(r)/365; cagr=(res["V"]/100)**(1/yrs)-1; sh=r.mean()/r.std()*np.sqrt(365) if r.std()>0 else 0
    out.append(dict(estrategia=name,V_final=round(res["V"],1),CAGR=round(cagr*100,1),Sharpe=round(sh,2),DDmax=round(res["dd"]*100,1),
        n_op=res["n"],acierto=round(res["wr"]*100,1) if res["n"] else None,EV_usd=round(res["ev"],2) if res["n"] else None,PF=round(res["pf"],2),
        expo=round(res["expo"],2),media_d_bp=round(r.mean()*1e4,2),IC95_bp=f"[{ci[0]*1e4:.1f},{ci[1]*1e4:.1f}]",p=round(p,4)))
    print(out[-1],flush=True)
pd.DataFrame(out).to_csv(f"res_{WIN}_neto.csv",index=False)

import sys,runpy
sys.argv=[sys.argv[0],sys.argv[1],"hold","none"]
import os; g=runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)),"bt.py"))
SP,F3,SMA=g["SP"],g["F3"],g["SMA"]
b=SP.BTC.dropna(); t=b.index[-1]
print("ultimo",t.date(),"BTC",b[t],"SMA100",round(b.rolling(100).mean()[t]),"SMA50",round(b.rolling(50).mean()[t]),"SMA200",round(b.rolling(200).mean()[t]))
x=(b>b.rolling(100).mean()); ch=x[x!=x.shift()].tail(4); print("cambios S5b:",[(d.date(),bool(v),round(b[d])) for d,v in ch.items()])
print("BTC ret 30d",round((b[t]/b.shift(30)[t]-1)*100,1),"desde max 2025-26",round((b[t]/b['2025':].max()-1)*100,1))
f=F3.loc[t].dropna().sort_values(); print("funding medio 3d por 8h (%):",(f*100).round(4).tail(6).to_dict(), "n>0.01%:",(f>0.0001).sum())

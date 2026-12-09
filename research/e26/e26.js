// E26 · backtest de la regla A (acumulación en piso) y bases B0/B1. Correr en una pestaña de
// https://data-api.binance.vision (consola). Velas 1w; la última (en formación) se descarta.
// ATH = máximo de los máximos semanales hasta la semana i inclusive; EMA200 sembrada en el primer cierre.
window.E26=async()=>{const res={};
for(const s of ["BTC","ETH"]){
const w=await fetch(`/api/v3/klines?symbol=${s}USDT&interval=1w&limit=1000`).then(r=>r.json());
const t=w.map(x=>new Date(x[0]).toISOString().slice(0,10)),c=w.map(x=>+x[4]),h=w.map(x=>+x[2]);const n=c.length-1;
const ema=[];let e=c[0];const a=2/201;for(let i=0;i<=n;i++){e=e+a*(c[i]-e);ema.push(e);}
const ath=[];let m=0;for(let i=0;i<=n;i++){m=Math.max(m,h[i]);ath.push(m);}
const fee=0.002;
function run(cond){const tr=[];let open=[];
for(let i=0;i<n;i++){const dd=c[i]/ath[i]-1;
 if(open.length){const avg=open.length/open.reduce((s,o)=>s+1/o.p,0);if(c[i]>=2*avg||dd>=-0.2){for(const o of open)o.exit={i,p:c[i]};open=[];}}
 if(cond(i,dd)){const o={i,p:c[i],t:t[i]};tr.push(o);open.push(o);} }
const st=H=>{const r=[];for(const o of tr){let j=o.exit&&o.exit.i<=o.i+H?o.exit.i:o.i+H;if(j>n-1)continue;const px=o.exit&&o.exit.i<=o.i+H?o.exit.p:c[j];r.push(px/o.p*(1-fee)-1);}
 if(!r.length)return"n0";r.sort((a,b)=>a-b);const mean=r.reduce((a,b)=>a+b,0)/r.length;return `n${r.length} m${(100*mean).toFixed(0)}% med${(100*r[r.length>>1]).toFixed(0)}% pos${(100*r.filter(x=>x>0).length/r.length).toFixed(0)}% worst${(100*r[0]).toFixed(0)}%`;};
const ep={};for(const o of tr){const y=o.t.slice(0,4);ep[y]=(ep[y]||0)+1;}
return {k26:st(26),k52:st(52),k104:st(104),n:tr.length,years:JSON.stringify(ep),first:tr[0]&&tr[0].t};}
res[s]={A:run((i,dd)=>dd<=-0.5&&c[i]<ema[i]),B1:run((i,dd)=>dd<=-0.5),B0:run(()=>true),now:{dd:c[n-1]/ath[n-1]-1,belowEma:c[n-1]<ema[n-1]}};}
return res;};
// Nota: el costo medio de la salida usa media armónica (tramos de igual nocional). La B0 también aplica la
// regla de salida (2× / DD ≤ 20 %), lo que la hace una base conservadora frente a "DCA y mantener".

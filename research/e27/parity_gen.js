global.window=global; require(__dirname + '/e27.js'); const E=E27;
let seed=7; const rnd=()=>{seed=(seed*16807)%2147483647;return seed/2147483647;};
const n=1500, START=Date.UTC(2023,0,1); const t=[],o=[],h=[],l=[],c=[]; let p=100;
for(let i=0;i<n;i++){t.push(START+i*300e3);o.push(p);let hi=p,lo=p;for(let k=0;k<5;k++){p*=1+(rnd()-0.5)*0.004;hi=Math.max(hi,p);lo=Math.min(lo,p);}h.push(hi);l.push(lo);c.push(p);}
E.UA=['X']; E.data={X:{t:Float64Array.from(t),o:Float64Array.from(o),h:Float64Array.from(h),l:Float64Array.from(l),c:Float64Array.from(c)}};
E.DEV_FROM=START+31*300e3; E.DEV_END=START+n*300e3;
const res=E.simulate({rmode:'R0',trig:'P1',a:1,b:2,tf:'5m',univ:'A'},false);
require('fs').writeFileSync(process.argv[2] || 'e27_parity_js.json', JSON.stringify({t,o,h,l,c, trades:res.trades.map(x=>[x.r,x.kind,x.side])}));
console.log(res.trades.length);

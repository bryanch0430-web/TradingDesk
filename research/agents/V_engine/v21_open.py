"""How many of the 73 round 4 validation rows can contain a 2021+ exit? Counts positions entered in 2015-2020 and still open on 2020-12-31 (dev rerun). No return is computed or printed. Then the round 4 report table against the JSON (daily statistics only)."""
from env import *
import json,re,stocks
stocks.B=OUT;P=stocks.load();import round4 as q
from concurrent.futures import ProcessPoolExecutor
def one(a):
    i,p,k,kw=a;Wt=q.R[i][1](k,*p);r=e.sim(P,Wt,1280*k,**kw);closed={(int(x[2]),int(x[0])) for x in r['trades']};return i,str(p),k,float(r['exp'][-1])
if __name__=='__main__':
    J=[(i,p,5,{}) for i,v in q.R.items() for p in v[2]]+[(i,(),k,{}) for i in q.R for k in(1,2,10)]+[(i,(),5,kw) for i in q.R for kw in(dict(mult=2),dict(delay=1))]
    with ProcessPoolExecutor(6) as ex:Z=list(ex.map(one,J))
    print('settings',len(Z),'| holding something on 2020-12-31:',sum(z[3]>0 for z in Z),'| flat:',[z[:3] for z in Z if z[3]<=0])
    d={(x[0],x[5]):x[6] for x in reversed(json.load(open(W/'research/results/round4.json',encoding='utf8'))) if x[3]==5 and not x[4] and not x[2]};ok=bad=0
    for l in (W/'research/reports/2026-12-28_round4_stocks.md').read_text(encoding='utf8').splitlines():
        c=[y.strip() for y in l.split('|')]
        if len(c)>7 and re.match(r'S0\d',c[1]):
            a,b=d[c[1][:3],'DISC'],d[c[1][:3],'VAL']
            for s_,v in zip(c[2:8],(a['cagr'],a['t'],a['ewt'],b['cagr'],b['t'],b['ewt'])):g=abs(float(re.findall(r'[-+]?\d+\.\d+',s_)[0])-v)<.0501;ok+=g;bad+=not g
    print('round 4 report table: agree',ok,'differ',bad)

"""How Yahoo treats spin-offs of index members: as split, as dividend, both, or not at all."""
import json
from common import *
import entity as N, replica as R
SPY=bars(read(W/'data/research/macro/raw/SPY.json'))[0]
def e(s):
    f=RAW/f'{s}.json'; return read(f) if f.exists() else None
n=0
for c in CH:
    if c['reason']!='spin-off' or c['action']!='add' or not '2000'<=c['date']<'2021': continue
    par=c['related'].split(',')[0].strip(); cand=[r for r in ROWS if r[0]==par and r[2]<=c['date'] and (not r[3] or r[3]>=c['date'])]
    if not cand: print(c['date'],c['ticker'],'parent',par,'not found as member'); continue
    ch=[x[0] for x in N.forward(cand[0])]; L=[l for l in json.load(open(OUT/'rows.json')) if l['ticker']==par and l['start']==cand[0][2]]
    b=L[0]['best'] if L and L[0]['used'] else next((x for x in reversed(ch) if (RAW/f'{x}.json').exists()),None)
    if not b: print(c['date'],c['ticker'],'parent',par,'no data'); continue
    rr=e(b); g=rr['meta']['gmtoffset']; k=R.px(b); i0=np.searchsorted(D,c['date']); w=range(i0-6,i0+7)
    if not all(i in k for i in w): print(c['date'],c['ticker'],'parent',par,b,'no bars there'); continue
    dv=[(D[i],round(k[i][5],3),round(k[i][5]/k[i-1][3],3)) for i in w if i-1 in k and k[i][5]/k[i-1][3]>.02]
    sp=[(day(v['date'],g),round(v['numerator']/v['denominator'],4)) for v in rr['events'].get('splits',{}).values() if D[i0-6]<=day(v['date'],g)<=D[i0+6]]
    x={i:k[i][3]/k[i-1][3]-SPY[i][3]/SPY[i-1][3] for i in w if i-1 in k}; m=min(x,key=x.get)
    print(c['date'],c['ticker'],'parent',par,b,'split',sp,'div',dv,'worst excess day',D[m],f'{x[m]:+.3f}')

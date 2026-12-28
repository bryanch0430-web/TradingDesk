"""Systematic list of symbols that passed from one company to another while index members were using them, and a volume-spike identity test."""
import json
from common import *
import entity as N, replica as R
print('--- rename INTO a symbol that another member company used earlier (Yahoo keeps the legal survivor, so the earlier user gets the wrong prices)')
for (tk,d),c in sorted(N.rem.items(),key=lambda x:x[0][1]):
    if c['reason'] not in('rename','domicile') or not c['related'] or d<'2000': continue
    for new in [x.strip() for x in c['related'].replace(';',',').split(',')]:
        prev=[r for r in ROWS if r[0]==new and r[2]<d]
        if prev: print(d,tk,c['company'],'->',new,'| earlier rows of',new,[(r[1],r[2],r[3]) for r in prev],'| file',new,'exists' if (RAW/f'{new}.json').exists() else MISS.get(new,'not fetched/requested'))
print('--- volume on the last session before joining / leaving vs median of the prior 50 (index funds trade then); low = identity doubt')
L=json.load(open(OUT/'rows.json')); jo=[];le=[]
for l in L:
    if not l['used']: continue
    k=R.px(l['best'])
    for ev,dte,act in (('join',l['start'],N.add),('leave',l['end'],N.rem)):
        if not dte or not '2000-04'<=dte<'2021': continue
        rs=act.get((l['ticker'],dte),{}).get('reason','?')
        if rs in('rename','domicile','spin-off'): continue
        i=np.searchsorted(D,dte); v=[k[t][4] for t in range(i-51,i-1) if t in k]; w=[k[t][4] for t in range(i-2,i+1) if t in k]
        if len(v)<30 or not w: continue
        q=max(w)/max(np.median(v),1); (jo if ev=='join' else le).append((q,l['ticker'],l['company'],l['best'],dte,rs))
for nm,z in (('join',jo),('leave',le)):
    z.sort(); print(nm,'n',len(z),'median ratio %.1f'%np.median([x[0] for x in z]),'below 1.8:'); print(*[f'   {x[0]:.2f} {x[1:]}' for x in z if x[0]<1.8],sep='\n')

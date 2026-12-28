"""Same check, time-local: list spans in which the SEC registrant behind the symbol carried a clearly different name during part of the span."""
from env import *
import pickle,json,re,pyarrow.parquet as pq
src=(OUT.parents[3]/'research/agents/V_engine/v5_identity.py').read_text(encoding='utf8').split('bad=[]')[0];exec(src.split('from env import *')[1])
flag=[]
for r,s,ch,h,n in used:
    cs=by.get(s,[])
    if not cs:continue
    c=cs[0];fn=json.loads(c['formerNames'] or '[]');a,z=max(r[2],'2000-01-01'),r[3] or '2020-12-31'
    x=[(f['name'],(f['from'] or '')[:10],(f['to'] or '')[:10]) for f in fn if (f['to'] or '9')[:10]>a and not sim(r[1],f['name'])]
    if x:flag.append((s,r[1],a,z,h,x,c['name']))
print(len(flag),'spans')
for f in flag:print('  ',f)

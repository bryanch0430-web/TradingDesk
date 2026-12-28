"""Independent identity check: the SEC company record (current ticker -> CIK -> former names with dates) against the index member's name, for every used span."""
from env import *
import pickle,json,re,pyarrow.parquet as pq
rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'))
t=pq.read_table(W/'data/research/sec/companies.parquet').to_pylist();by={}
for c in t:
    for k in re.split(r'[,\s|;\[\]\'"]+',c['tickers'] or ''):
        if k:by.setdefault(k.replace('-','.'),[]).append(c)
STOP={'the','corp','corporation','inc','co','company','companies','group','ltd','plc','limited','holdings','holding','new','of','and','international','industries','intl','systems','national','american','united','first','general','technologies','financial','services','global','energy','de','sa','nv','&','stores','communications'}
def toks(x):return [w for w in re.sub(r"[^a-z0-9 ]",' ',x.lower().replace('&',' ').replace("'",'')).split()]
def sim(a,b):
    A,B=toks(a),toks(b);SA,SB=set(A)-STOP,set(B)-STOP
    if SA&SB or (A and B and A[0]==B[0]):return True
    ja,jb=''.join(A),''.join(B);return ja[:5]==jb[:5]
bad=[];nocik=[];okn=0
for r,s,ch,h,n in used:
    cs=by.get(s,[])
    if not cs:nocik.append((s,r[1],r[2],r[3]));continue
    c=cs[0];fn=json.loads(c['formerNames'] or '[]');a,z=max(r[2],'2000-01-01'),r[3] or '2020-12-31'
    # names in use during the span: former names whose [from,to] overlaps, or current name if last change is before the span end
    nm=[f['name'] for f in fn if (f['to'] or '9')[:10]>=a and (f['from'] or '0')[:10]<=z];last=max([(f['to'] or '')[:10] for f in fn] or ['']);
    if last<z:nm.append(c['name'])
    allnm=[f['name'] for f in fn]+[c['name']]
    if any(sim(r[1],x) for x in nm):okn+=1
    else:bad.append((s,r[1],r[2],r[3],h,'names then',sorted(set(nm)),'| all',sorted(set(allnm))))
print('used spans',len(used),'name agrees',okn,'disagrees',len(bad),'no SEC record for the symbol',len(nocik))
for b in bad:print('  ',b)
print('no record:',nocik)

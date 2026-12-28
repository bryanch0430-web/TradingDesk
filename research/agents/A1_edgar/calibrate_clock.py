"""Per-CIK calibration of the acceptance clock using only EDGAR rules. Metadata only."""
import csv,sys,collections
sys.path.insert(0,sys.argv[2]); from tz_rule import cand
R=list(csv.DictReader(open(sys.argv[1],encoding='utf8')))
g=collections.defaultdict(list)
for r in R: g[r['cik']].append(r)
def bad(r,k):
    e=cand(r['acceptance'],k); x=e.hour+e.minute/60
    return (not 6<=x<=22.05) or ((r['filing_date']==e.date().isoformat())!=(x<17.55))
K={};tot=res=0;act=collections.defaultdict(collections.Counter);rate=[];amb=0
for c,rows in g.items():
    s={k:sum(bad(r,k) for r in rows) for k in(-1,0,1)}; o=sorted(s.values())
    if len(rows)<8: continue
    if o[0]==o[1]: amb+=1; continue
    k=min(s,key=s.get); K[c]=k; tot+=len(rows); res+=s[k]; rate.append(s[k]/len(rows))
    last=max(r['filing_date'] for r in rows)[:4]
    act['last filing 2026' if last=='2026' else 'last filing 2021-25' if last>='2021' else 'last filing <=2020'][k]+=1
print('CIKs decided',len(K),'ambiguous',amb,'rows',tot,'residual rule breaks',res,'= %.2f%%'%(100*res/tot))
print('CIKs whose residual rate is 0:',sum(x==0 for x in rate),' >5%:',sum(x>.05 for x in rate))
for a in act: print(a,dict(act[a]))
y=collections.defaultdict(collections.Counter); aw=collections.Counter()
for c,k in K.items():
    for r in g[c]:
        if bad(r,k): continue
        e=cand(r['acceptance'],k); x=e.hour+e.minute/60; yy=r['filing_date'][:4]; y[yy]['n']+=1
        s='pre' if x<9.5 else 'day' if x<16 else 'post'; y[yy][s]+=1; y[yy]['next']+=x>=17.5
        t=cand(r['acceptance'],-1); tx=t.hour+t.minute/60; naive='pre' if tx<9.5 else 'day' if tx<16 else 'post'
        u=cand(r['acceptance'],0); ux=u.hour+u.minute/60; nu='pre' if ux<9.5 else 'day' if ux<16 else 'post'
        aw['n']+=1; aw['wrong session if read as ET']+=naive!=s; aw['wrong session if read as UTC']+=nu!=s
print(dict(aw))
for k in sorted(y):
    n=y[k]['n']; print(k,n,{a:round(100*y[k][a]/n,1) for a in('pre','day','post','next')})

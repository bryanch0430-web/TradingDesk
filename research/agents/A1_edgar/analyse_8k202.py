"""Metadata-only checks on the 8k_202.csv sample (no prices)."""
import csv,sys,collections,datetime as dt
sys.path.insert(0,sys.argv[2]); from tz_rule import cand
R=list(csv.DictReader(open(sys.argv[1],encoding='utf8')))
print('rows',len(R),'ciks',len({r['cik'] for r in R}),'dates',min(r['filing_date'] for r in R),max(r['filing_date'] for r in R)); print(collections.Counter(r['form'] for r in R))
def viol(rows,k):
    h=d=0
    for r in rows:
        e=cand(r['acceptance'],k); x=e.hour+e.minute/60
        h+=not 6<=x<=22.05; d+=(r['filing_date']==e.date().isoformat())!=(x<17.55)
    return h,d
for k in(-1,0,1): print('k=%+d (hours outside 06-22, breaks of 17:30 rule):'%k,viol(R,k))
# per CIK: which k fits best
g=collections.defaultdict(list)
for r in R: g[r['cik']].append(r)
best=collections.Counter()
for c,rows in g.items():
    if len(rows)<8: continue
    s={k:sum(viol(rows,k)) for k in(-1,0,1)}; m=min(s.values()); best[tuple(k for k in s if s[k]==m)]+=1
print('best-fitting clock per CIK file (>=8 rows):',best)
y=collections.defaultdict(collections.Counter)
for r in R:
    e=cand(r['acceptance'],-1); x=e.hour+e.minute/60; yy=r['filing_date'][:4]
    y[yy]['n']+=1; y[yy]['pre' if x<9.5 else 'day' if x<16 else 'post']+=1; y[yy]['next']+=r['filing_date']>r['acceptance'][:10]
for k in sorted(y): n=y[k]['n']; print(k,n,{a:round(100*y[k][a]/n,1) for a in('pre','day','post','next')})

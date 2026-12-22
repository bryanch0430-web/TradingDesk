import sys,json,pathlib,collections,io,contextlib
import numpy as np
S=pathlib.Path(__file__).parent;sys.path.insert(0,str(S))
with contextlib.redirect_stdout(io.StringIO()):
    import stress as z
e=z.e;b=z.broad;nd=np.full(e.C.shape,np.nan);nd[:-1]=3*(e.C[1:]/e.C[:-1]-1);Z=np.zeros(e.C.shape)
v=e.stat(nd,b,e.conf,.0015,1,Z);print('N9 confirmation t %.3f p %.6f vs needed %.6f'%(v['t'],e.Phi(v['t']),.05/52))
full=(1+z.Bo)*(1+z.Bd)-1
z.line('N9 real funds net 15',full,b,.0015);z.line('N9 real funds net 30',full,b,.003)
yr=np.array([int(d[:4]) for d in e.days]);a=e.D>='2000-01-01'
v=e.stat(nd,b&~np.isin(yr,(2008,2009,2020))[:,None],a,.0015,1,Z);print('N9 index without 2008/09/20 %+.3f t%.1f d%d'%(v['m'],v['t'],v['d']))
# signal known at 15:30 (first six hourly bars), buy the 15:30 price
P=collections.defaultdict(dict)
for f,s in z.U.items():
    by=collections.defaultdict(dict)
    for t,o,h,l,c in json.loads((S/'idx'/f'{s}_1h.json').read_text()):by[t[:10]][t[11:16]]=(o,h,l,c)
    for d,x in by.items():
        if len(x)!=7:continue
        k=sorted(x);hi=max(x[q][1] for q in k[:6]);lo=min(x[q][2] for q in k[:6]);p=x['15:30'][0]
        P[d][f]=((p-lo)/(hi-lo) if hi>lo else 1,p,x['09:30'][0],x['15:30'][3],x['10:30'][0])
ds=sorted(d for d in P if len(P[d])==7 and d in e.ix);L=collections.defaultdict(list)
for p,d in zip(ds,ds[1:]):
    if e.ix[d]!=e.ix[p]+1:continue
    lo=[f for f in P[p] if P[p][f][0]<.2]
    if len(lo)>=5:
        for f in lo:
            L['15:30 signal: buy 15:30, sell next close'].append((d,3*(P[d][f][3]/P[p][f][1]-1)-.0015));L['15:30 signal: buy 15:30, sell next open'].append((d,3*(P[d][f][2]/P[p][f][1]-1)-.0015));L['15:30 signal: buy next open, sell close'].append((d,3*(P[d][f][3]/P[d][f][2]-1)-.0015))
for k,X in L.items():
    n=len(X);m=sum(r for _,r in X)/n;q=collections.defaultdict(float)
    for d,r in X:q[d]+=r-m
    print(k,f'net15 n={n}/{len(q)}d {100*m:+.3f}% t{m/(sum(x*x for x in q.values())**.5/n):+.1f}')

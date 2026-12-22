import json,pathlib,collections,math,datetime as dt,importlib.util,sys
import numpy as np
S=pathlib.Path(__file__).parent;sys.path.insert(0,str(S));import edge as e
U=dict(SPX='SPY',SEMI='SMH',TECH='XLK',FIN='XLF',BIO='XBI',SMALL='IWM',ENERGY='XLE')
rows=collections.defaultdict(list)
half=None;alld=set()
for fi,(f,s) in enumerate(U.items()):
    by=collections.defaultdict(dict)
    for t,o,h,l,c in json.loads((S/'idx'/f'{s}_1h.json').read_text()):
        by[t[:10]][t[11:16]]=(o,h,l,c)
    ds=sorted(d for d in by if len(by[d])==7 and d in e.ix);alld|=set(ds)
    for p,d in zip(ds,ds[1:]):
        i=e.ix[d];v=e.vol[i-1,fi]
        if e.ix[p]!=i-1 or not v>0:continue
        x=by[d];pc=by[p]['15:30'][3];op=x['09:30'][0];cl=x['15:30'][3]
        q={'H1':x['10:30'][0],'H2':x['12:30'][0],'H3':x['14:30'][0]}
        for k,px in q.items():
            m=(px/pc-1)/v;sg=1 if m>.5 else -1 if m<-.5 else 0
            if sg:rows[k].append((d,3*sg*(cl/px-1),sg))
        g=op/pc-1;fh=q['H1']/op-1
        if g*fh<0:rows['H4'].append((d,3*np.sign(fh)*(cl/q['H1']-1),np.sign(fh)))
        if g*fh>0:rows['H5'].append((d,3*np.sign(fh)*(cl/q['H1']-1),np.sign(fh)))
ds=sorted(alld);mid=ds[len(ds)//2];print('hourly days',len(ds),ds[0],mid,ds[-1])
def st(L):
    n=len(L);
    if n<20:return 'few'
    m=sum(r for _,r,_ in L)/n;a=collections.defaultdict(float)
    for d,r,_ in L:a[d]+=r-m
    se=math.sqrt(sum(v*v for v in a.values()))/n;return f'n={n:4d}/{len(a)}d gross {100*m:+.3f} net15 {100*m-.15:+.3f} (gross t {m/se:+.1f}, net t {(m-.0015)/se:+.1f})'
for k in sorted(rows):
    L=rows[k]
    for sd,lab in((0,'both'),(1,'bull'),(-1,'inverse')):
        Z=[x for x in L if sd==0 or x[2]==sd];print(k,f'{lab:8s}','1st half',st([x for x in Z if x[0]<mid]),'| 2nd half',st([x for x in Z if x[0]>=mid]))

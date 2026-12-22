import sys,json,pathlib,collections
import numpy as np
S=pathlib.Path(__file__).parent;sys.path.insert(0,str(S));import edge as e
BULL=dict(SPX='UPRO',SEMI='SOXL',TECH='TECL',FIN='FAS',BIO='LABU',SMALL='TNA',ENERGY='ERX');INV=dict(SPX='SPXU',SEMI='SOXS',TECH='TECS',FIN='FAZ',BIO='LABD',SMALL='TZA',ENERGY='ERY')
SEG=[('design_hist','2009-01-01','2019-12-31'),('sealed_hist','2020-01-01','2025-10-15'),('spent_290','2025-10-16','2026-12-31')]
def fund(mp):
    on=np.full(e.C.shape,np.nan);dayr=on.copy()
    for j,f in enumerate(e.F):
        for g,a,z in SEG:
            b=json.loads((S/'hist'/g/g/f'{mp[f]}.json').read_text())['bars']
            for p,q in zip(b,b[1:]):
                i=e.ix.get(p[0]);k=e.ix.get(q[0])
                if i is None or k!=i+1 or not(a<=p[0]<=z):continue
                on[i,j]=float(q[1])/float(p[4])-1;dayr[i,j]=float(q[4])/float(q[1])-1
    return on,dayr
Bo,Bd=fund(BULL);Io,Id=fund(INV);z=np.zeros(e.C.shape);tr=~np.isnan(e.C);low=e.ibs<.2
broad=low&(low.sum(1)>=5)[:,None]
WW={k:w for k,w in e.wm.items() if k!='A 00-08'};WW['ALL 09-26']=e.wm['DISC 09-19']|e.wm['B 20-25']|e.wm['C 25-26']
lag=np.vstack([np.zeros((1,7),bool),e.up[:-1]])
def line(nm,R,m,c=0,w=WW):
    print(f'{nm:44s}'+' | '.join(f"{k[:9]} {v['m']:+.3f}%(t{v['t']:+.1f},n{v['n']},w{v['w']:.0f}%)" for k,v in ((k,e.stat(R,m,q,c,1,z)) for k,q in w.items())))
print('REAL LEVERAGED FUNDS, signals from the 1x fund\n-- overnight, no cost')
for nm,R,m in(('bull always',Bo,tr),('bull trend up',Bo,e.up),('bull trend up, trend known a day earlier',Bo,lag),('bull trend down',Bo,e.dn),('bull IBS<.2',Bo,low),('bull IBS<.2 & trend up',Bo,low&e.up),('bull IBS>=.2 & trend up',Bo,(e.ibs>=.2)&e.up),('inverse always',Io,tr),('inverse trend up (index)',Io,e.up),('inverse trend down (index)',Io,e.dn)):line(nm,R,m)
print('-- next day session after that night, no cost');line('bull trend up',Bd,e.up);line('bull always',Bd,tr);line('inverse always',Id,tr);line('inverse trend up (index)',Id,e.up)
print('-- broad weak close: next open to close, net 15 / 30 bps');line('broad 5of7',Bd,broad,.0015);line('broad 5of7, 30bps',Bd,broad,.003)
print('\nOVERNIGHT RISK, real bull funds, 2009-2026')
al=WW['ALL 09-26'][:,None]
for nm,m in(('trend up',e.up),('trend down',e.dn)):
    x=Bo[m&al&~np.isnan(Bo)];print(nm,'n',len(x),'sd %.2f%%'%(100*x.std()),'5pct %.2f%% 1pct %.2f%% worst %.1f%%'%tuple(100*np.percentile(x,[5,1,0])),'nights below -2.5%%: %.1f%%'%(100*(x<-.025).mean()))
yr=np.array([int(d[:4]) for d in e.days]);on3=np.full(e.C.shape,np.nan);on3[:-1]=3*(e.O[1:]/e.C[:-1]-1)
print('overnight trend up by year (3x index):',' '.join(f"{y}:{100*np.nanmean(np.where(e.up&(yr==y)[:,None],on3,np.nan)):+.2f}" for y in range(2000,2027)))
print('by sector, real funds trend up:',{BULL[f]:round(100*float(np.nanmean(np.where(e.up&al,Bo,np.nan)[:,j])),3) for j,f in enumerate(e.F)})
R=3*e.ret(1);b=e.bench(R);full=np.ones(len(e.days),bool)&(e.D>='2000-01-01')
print('\nBROAD WEAK CLOSE robustness, 3x index, net 15 bps, 2000-2026')
for th in(.1,.15,.2,.25,.3):
    l=e.ibs<th;print('IBS<',th,{k:(lambda v:f"{v['m']:+.2f} t{v['t']:+.1f} d{v['d']}")(e.stat(R,l&(l.sum(1)>=k)[:,None],full,.0015,1,b)) for k in(3,4,5,6,7)})
for j,f in enumerate(e.F):
    m=broad.copy();m[:,j]=False;v=e.stat(R,m,full,.0015,1,b);print('without',f,f"{v['m']:+.3f} t{v['t']:+.1f}",end='; ')
v=e.stat(R,broad&~np.isin(yr,(2008,2009,2020))[:,None],full,.0015,1,b);print('\nwithout 2008, 2009, 2020:',f"{v['m']:+.3f} t{v['t']:+.1f} d{v['d']}")
dm=np.array([R[i][broad[i]].mean()-.0015 if broad[i].any() and not np.isnan(R[i]).all() else np.nan for i in range(len(R))])
g=dm[full&~np.isnan(dm)];print('days',len(g),'day mean %+.3f%% sd %.2f%% win %.0f%% worst %.1f%% top10 days share of total %.0f%%'%(100*g.mean(),100*g.std(),100*(g>0).mean(),100*g.min(),100*np.sort(g)[-10:].sum()/g.sum()))
print('by year:',' '.join(f"{y}:{100*np.nanmean(dm[yr==y]):+.1f}({int((~np.isnan(dm[yr==y])).sum())})" for y in range(2000,2027) if (~np.isnan(dm[yr==y])).any()))
h=collections.defaultdict(list)
U=dict(SPX='SPY',SEMI='SMH',TECH='XLK',FIN='XLF',BIO='XBI',SMALL='IWM',ENERGY='XLE')
for j,f in enumerate(e.F):
    by=collections.defaultdict(dict)
    for t,o,hi,l,c in json.loads((S/'idx'/f'{U[f]}_1h.json').read_text()):by[t[:10]][t[11:16]]=(o,c)
    ds=sorted(d for d in by if len(by[d])==7 and d in e.ix)
    for p,d in zip(ds,ds[1:]):
        i=e.ix[p]
        if e.ix[d]!=i+1:continue
        if e.up[i,j]:h['trend up: 15:30 to next open'].append((d,3*(by[d]['09:30'][0]/by[p]['15:30'][0]-1)));h['trend up: close to next open'].append((d,3*(by[d]['09:30'][0]/by[p]['15:30'][1]-1)));h['trend up: 15:30 to close'].append((d,3*(by[p]['15:30'][1]/by[p]['15:30'][0]-1)))
        if broad[i,j]:
            for k in('09:30','10:30'):h[f'broad weak close: buy {k}, sell close (gross)'].append((d,3*(by[d]['15:30'][1]/by[d][k][0]-1)))
print('\nTIMING CHECK, hourly bars 2024-01 to 2026-12')
for k,L in h.items():
    n=len(L);m=sum(r for _,r in L)/n;a=collections.defaultdict(float)
    for d,r in L:a[d]+=r-m
    print(k,f"n={n}/{len(a)}d {100*m:+.3f}% t{m/(sum(v*v for v in a.values())**.5/n):+.1f}")

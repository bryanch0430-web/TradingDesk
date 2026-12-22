import sys,json,pathlib
import numpy as np
S=pathlib.Path(__file__).parent;sys.path.insert(0,str(S));import edge as e
T=e.T;C,O,r,vol,ibs,up=e.C,e.O,e.r,e.vol,e.ibs,e.up;low=ibs<.2;broad=low&(low.sum(1)>=5)[:,None]
night=np.full(C.shape,np.nan);night[:-1]=3*(O[1:]/C[:-1]-1);nd=np.full(C.shape,np.nan);nd[:-1]=3*(C[1:]/C[:-1]-1)
m5=np.full(C.shape,np.nan);m5[5:]=C[5:]/C[:-5]-1
def low1(x):return np.where(np.isnan(x),9,x)==np.where(np.isnan(x),9,x).min(1,keepdims=True)
def add(n,m,R,h):return n,(R,m&~np.isnan(R),h,e.bench(R))
def other(s,L):
    A=np.array([[json_[s].get(d,[np.nan]*4)] for d in e.days],float);return e.feats(A)
json_={s:{b[0]:b[1:5] for b in json.loads((e.I/f'{s}.json').read_text())['bars']} for s in('GLD','SLV','TLT')}
g,s,t=[other(k,0) for k in('GLD','SLV','TLT')]
def nt(f,L):
    x=np.full(f['C'].shape,np.nan);x[:-1]=L*(f['O'][1:]/f['C'][:-1]-1);return x
def hh(f,L,h):
    x=np.full(f['C'].shape,np.nan);x[:T-h]=L*(f['C'][h:]/f['O'][1:T-h+1]-1);return x
mon=np.array([d.month for d in e.dd]);nm=np.array([d.month for d in e.nxt]);me=nm!=mon
i6=np.zeros(T,bool);pos=[e.cp[d] for d in e.dd]
for i,p in enumerate(pos): i6[i]=e.cal[p+5].month==e.cal[p+1].month and e.cal[p+6].month!=e.cal[p+5].month
c=dict([add('N1 night IBS<.2 up',low&up,night,1),add('N2 night IBS<.1',ibs<.1,night,1),add('N3 night broad weak',broad,night,1),
add('N4 night VIX>1.1x10d',e.allf(e.V>1.1*e.v10),night,1),add('N5 night pre-FOMC',e.allf([d in e.fomc for d in e.nxt]),night,1),add('N6 night month end',e.allf(me),night,1),
add('N7 night day<-1vol, up',(r<-vol)&up,night,1),add('N8 night top2 63d, up',e.rank&up,night,1),add('N9 n+d broad weak',broad,nd,1),add('N10 n+d RSI2<10, up',(e.rsi<10)&up,nd,1),
add('N11 worst 5d sector, up',low1(m5)&up,3*e.ret(5),5),add('N12 best sector >1vol',low1(-r)&(r>vol),3*e.ret(1),1),
add('N13 gold night, up',g['C']>g['sma'],nt(g,2),1),add('N14 silver night, up',s['C']>s['sma'],nt(s,2),1),
add('N15 bonds month end',i6[:,None]&~np.isnan(t['C']),hh(t,3,5),5),add('N16 gold 20d high, up',(g['C']>=g['hi20'])&(g['C']>g['sma']),hh(g,2,5),5)])
print('needed one-sided p in confirmation: %.5f'%(.05/52))
e.run(c,.0015,'ROUND 2 net 15 bps');e.run(c,.003,'ROUND 2 net 30 bps')
# pool check: real leveraged funds
import contextlib,io
with contextlib.redirect_stdout(io.StringIO()):
    import stress as z
print('\nPOOL CHECK, real leveraged bull funds, 2009-01 to 2026-12, whole pool split across funds in an uptrend')
w=z.WW['ALL 09-26']
def pool(R,m,cost,lab,w=w):
    M=m&~np.isnan(R);x=np.array([R[i][M[i]].mean()-cost if M[i].any() else 0. for i in np.nonzero(w)[0]])
    q=np.cumprod(1+x);dd=(q/np.maximum.accumulate(q)-1).min()
    print(f"{lab:52s} mean {100*x.mean():+.3f}%/day, days >=+1%: {100*(x>=.01).mean():.0f}%, days <=-1%: {100*(x<=-.01).mean():.0f}%, losing days {100*(x<0).mean():.0f}%, max drawdown {100*dd:.0f}%, per year {100*(q[-1]**(252/len(q))-1):+.0f}%")
pool(z.Bo,up,0,'overnight in uptrend, no cost (already holding)');pool(z.Bo,up,.0015,'overnight in uptrend, 15 bps');pool(z.Bo,up,.003,'overnight in uptrend, 30 bps')
pool(z.Bo,low&up,.0015,'overnight, IBS<.2 and uptrend, 15 bps');pool(z.Bd,broad,.0015,'day after broad weak close, 15 bps')
full=(1+z.Bo)*(1+np.where(np.isnan(z.Bd),0,z.Bd))-1;pool(full,np.ones(up.shape,bool),0,'buy and hold all 7, rebalanced daily, no cost')
print('1%% a day compounded for 252 days = x%.1f'%1.01**252)

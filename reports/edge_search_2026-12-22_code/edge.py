import sys,json,re,pathlib,math,datetime as dt
import numpy as np
S=pathlib.Path(__file__).parent;I=S/'idx'
W={'DISC 09-19':('2009-01-01','2019-12-31'),'A 00-08':('2000-01-01','2008-12-31'),'B 20-25':('2020-01-01','2025-10-15'),'C 25-26':('2025-10-16','2026-12-18')}
raw={s:{b[0]:b[1:5] for b in json.loads((I/f'{s}.json').read_text())['bars']} for s in('SPY','SMH','XLK','XLF','IBB','XBI','IWM','XLE')}
days=sorted(raw['SPY']);T=len(days);ix={d:i for i,d in enumerate(days)};D=np.array(days)
F=['SPX','SEMI','TECH','FIN','BIO','SMALL','ENERGY'];M=dict(zip(F,('SPY','SMH','XLK','XLF','IBB','IWM','XLE')))
def arr(s):return np.array([raw[s].get(d,[np.nan]*4) for d in days],float)
A=np.stack([arr(M[f]) for f in F],1) # T,N,4
xbi=arr('XBI');cut=ix['2009-01-02'];b=F.index('BIO')
lb=ix['2006-03-01']
def roll(x,n,fn):
    o=np.full(x.shape,np.nan);w=np.lib.stride_tricks.sliding_window_view(x,n,axis=0);o[n-1:]=fn(w,axis=-1);return o
def feats(A):
    O,H,L,C=[A[...,k] for k in range(4)];r=np.full(C.shape,np.nan);r[1:]=C[1:]/C[:-1]-1
    vol=roll(r,20,np.std);d=np.diff(C,axis=0,prepend=np.nan*C[:1]);up=np.maximum(d,0);dn=np.maximum(-d,0)
    au=np.zeros_like(C);ad=np.zeros_like(C)
    for i in range(1,len(C)):
        au[i]=np.where(np.isnan(d[i]),0,(au[i-1]+up[i])/2);ad[i]=np.where(np.isnan(d[i]),0,(ad[i-1]+dn[i])/2)
    with np.errstate(all='ignore'):
        rsi=100*au/(au+ad);ibs=np.where(H>L,(C-L)/(H-L),np.nan)
    m63=np.full(C.shape,np.nan);m63[63:]=C[63:]/C[:-63]-1
    return dict(O=O,H=H,L=L,C=C,r=r,vol=vol,rsi=rsi,ibs=ibs,sma=roll(C,200,np.mean),hi20=roll(C,20,np.max),lo20=roll(C,20,np.min),vmed=roll(vol,252,np.median),m63=m63)
f=feats(A);fx=feats(np.repeat(xbi[:,None,:],1,1))
for k in f:f[k][cut:,b]=fx[k][cut:,0]
O,H,L,C,r,vol,rsi,ibs=[f[k] for k in('O','H','L','C','r','vol','rsi','ibs')]
up=C>f['sma'];dn=C<f['sma'];hv=vol>f['vmed'];lv=vol<f['vmed'];N=len(F)
gap=np.full(C.shape,np.nan);gap[:-1]=O[1:]/C[:-1]-1  # gap at t+1 seen from t
def allf(m):return np.repeat(np.asarray(m)[:,None],N,1)
dd=[dt.date.fromisoformat(x) for x in days]
import exchange_calendars as xc
cal=[x.date() for x in xc.get_calendar('XNYS',start='1998-01-02',end='2027-01-15').sessions];cp={d:i for i,d in enumerate(cal)}
nxt=[cal[cp[d]+1] for d in dd];nx2=[cal[cp[d]+2] for d in dd]
bd=lambda a,b:sum((a+dt.timedelta(k)).weekday()<5 for k in range(1,(b-a).days))
vx=dict(json.loads((I/'VIX.json').read_text()));V=np.array([vx.get(d,np.nan) for d in days]);v10=roll(V[:,None],10,np.mean)[:,0]
MN={m:i+1 for i,m in enumerate('January February March April May June July August September October November December'.split())}
def md(m,ds,y):
    last=ds.split('-')[-1];mo=re.split('[-/]',m)[-1].strip();mo=next(v for k,v in MN.items() if k.startswith(mo[:3]));return dt.date(y,mo,int(re.sub(r'\D','',last)))
fomc=set()
for y in range(2000,2021):
    for t in re.findall(r'<h5[^>]*>([^<]*)',(S/'fomc'/f'{y}.htm').read_text(errors='ignore')):
        m=re.match(r'\s*([A-Z][a-z]+)(?:[/ ]+([A-Z][a-z]+))?\s+(\d+)(?:\s*-\s*(?:([A-Z][a-z]+)\s+)?(\d+))?\s*Meeting',t)
        if m and 'unscheduled' not in t.lower():
            mo=m[4] or m[2] or m[1];fomc.add(dt.date(y,next(v for k,v in MN.items() if k[:3]==mo[:3]),int(m[5] or m[3])))
c=(S/'fomc'/'cal.htm').read_text(errors='ignore')
for p in re.split(r'(?=20\d\d FOMC Meetings)',c)[1:]:
    y=int(p[:4])
    for mo,ds in zip(re.findall(r'fomc-meeting__month[^>]*>(?:<strong>)?([^<]*)',p),re.findall(r'fomc-meeting__date[^>]*>([^<]*)',p)):
        if 'unscheduled' in ds or 'vote' in ds or 'cancel' in ds.lower():continue
        fomc.add(md(mo,re.sub(r'\(.*','',ds),y))
nf={y:sum(x.year==y for x in fomc) for y in range(2000,2027)}
low3=np.zeros(C.shape,bool);low3[3:]=(r[3:]<0)&(r[2:-1]<0)&(r[1:-2]<0)
rank=np.argsort(np.argsort(-np.where(np.isnan(f['m63']),-9,f['m63']),1),1)<2
E={ # id:(mask,h,sign)
'E1 IBS<.2':(ibs<.2,1,1),'E2 IBS<.2 trend up':((ibs<.2)&up,1,1),'E3 IBS<.2 high vol':((ibs<.2)&hv,1,1),
'E4 IBS<.2 broad 5of7':((ibs<.2)&((ibs<.2).sum(1)>=5)[:,None],1,1),'E5 IBS<.2 gap down':((ibs<.2)&(gap<0),1,1),
'E6 RSI2<10 trend up':((rsi<10)&up,3,1),'E7 3 lower closes, up':(low3&up,3,1),'E8 day < -2 vol':(r<-2*np.vstack([vol[:1]*np.nan,vol[:-1]]),1,1),
'E9 20d high, trend up':((C>=f['hi20'])&up,5,1),'E10 top2 63d, trend up':(rank&up,5,1),'E11 trend up, low vol':(up&lv,5,1),
'E12 turn of month':(allf([n.month!=m.month for n,m in zip(nxt,nx2)]),4,1),
'E13 pre-holiday':(allf([bd(n,m)>0 for n,m in zip(nxt,nx2)]),1,1),
'E14 down Monday->Tue':((r<0)&allf([d.weekday()==0 for d in dd]),1,1),
'E15 VIX>1.1x10d':(allf(V>1.1*v10),3,1),'E16 pre-FOMC to decision':(allf([m in fomc for m in nx2]),2,1),
'E17 gap up >.5vol':(gap>.5*vol,1,1),'E18 gap down reversal':(gap<-.5*vol,1,1),
'E19 INV IBS>.8 downtrend':((ibs>.8)&dn,1,-1),'E20 INV 20d low downtrend':((C<=f['lo20'])&dn,3,-1)}
def nw(num,days_,n,lag):
    v=np.zeros(T);np.add.at(v,days_,num);s=(v*v).sum()
    for k in range(1,lag):s+=2*(1-k/lag)*(v[k:]*v[:-k]).sum()
    return math.sqrt(max(s,1e-30))/n
def stat(R,mask,win,cost,lag,ex):
    m=mask&win[:,None]&~np.isnan(R);n=m.sum()
    if n<20:return dict(n=int(n),m=np.nan,t=np.nan,x=np.nan,xt=np.nan,w=np.nan,d=0)
    x=R[m]-cost;di=np.nonzero(m)[0];mu=x.mean();e=(R-ex)[m]
    return dict(n=int(n),m=100*mu,t=mu/nw(x-mu,di,n,lag),x=100*e.mean(),xt=e.mean()/nw(e-e.mean(),di,n,lag),w=100*(x>0).mean(),d=len(set(di)))
wm={k:(D>=a)&(D<=z) for k,(a,z) in W.items()};conf=wm['A 00-08']|wm['B 20-25']|wm['C 25-26']
def ret(h):
    R=np.full(C.shape,np.nan);R[:T-h]=C[h:]/O[1:T-h+1]-1;return R
def bench(R):
    e=np.full(R.shape,np.nan)
    for w in wm.values():e[w]=np.nanmean(R[w],0)
    return e
Phi=lambda z:.5*math.erfc(z/2**.5)
def show(c,cost):
    return {k:stat(c[0],c[1],w,cost,c[2],c[3]) for k,w in {**wm,'A+B+C':conf}.items()}
def run(cands,cost,title):
    print('\n==',title,'| mean% per trade (t) [excess over average same trade %, t]');res={}
    for nm,c in cands.items():
        o=show(c,cost);res[nm]=o;p=o['DISC 09-19'];ok=p['m']>0 and p['t']>=2 and p['x']>0
        print(f"{nm:26s}{'*' if ok else ' '} "+' | '.join(f"{k[:4].strip()} n={v['n']:5d}/{v['d']:4d}d {v['m']:+.3f}({v['t']:+.1f})[{v['x']:+.2f},{v['xt']:+.1f}]" for k,v in o.items()))
    pr=[k for k,o in res.items() if o['DISC 09-19']['m']>0 and o['DISC 09-19']['t']>=2 and o['DISC 09-19']['x']>0]
    ps=sorted((Phi(res[k]['A+B+C']['t']),k) for k in pr);holm=0
    for i,(p,k) in enumerate(ps):
        holm=max(holm,min(1,p*(len(ps)-i)));al=all(res[k][w]['m']>0 for w in list(W)[1:]);print('  PROMOTED',k,'| all windows +',al,'| Holm p %.4f'%holm,'=>','PASS' if al and holm<.05 else 'FAIL')
if __name__=='__main__':
    print('sessions',T,'missing cells since 2001-03',int(np.isnan(C[ix['2001-03-01']:]).sum()),'FOMC per year',nf)
    ca={}
    for nm,(m,h,s) in E.items():
        R=3*s*ret(h);ca[nm]=(R,m,h,bench(R))
    run(ca,.0015,'ENTRY net 15 bps, 3x units');run(ca,.0030,'ENTRY net 30 bps')
    on=np.full(C.shape,np.nan);on[:-1]=3*(O[1:]/C[:-1]-1);we=allf([(n-d).days>=3 for n,d in zip(nxt,dd)]);tr=np.ones(C.shape,bool)
    X={'X1 bull':(on,tr),'X2 bull trend up':(on,up),'X3 bull trend down':(on,dn),'X4 bull IBS<.2':(on,ibs<.2),'X5 bull IBS>.8':(on,ibs>.8),'X6 bull high vol':(on,hv),'X7 bull weekend':(on,we),
       'X8 inv':(-on,tr),'X9 inv trend down':(-on,dn),'X10 inv IBS<.2':(-on,ibs<.2),'X11 inv IBS>.8':(-on,ibs>.8)}
    run({k:(R,m,1,np.zeros(C.shape)) for k,(R,m) in X.items()},0,'FREE: hold overnight vs sell at close (no cost)')

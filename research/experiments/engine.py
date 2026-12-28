"""Next-open daily portfolio simulator with order-level costs. Holdout dates are locked unless the caller unlocks a named candidate."""
import json,math,os,pathlib,datetime as dt
import numpy as np
ROOT=pathlib.Path(__file__).resolve().parents[2]
RAW=pathlib.Path(os.environ.get('RESEARCH_RAW',ROOT/'data/research/raw'))
BAN={'QQQ','TQQQ','SQQQ','QLD','QID','PSQ','QQQM','ONEQ'}
WHT=.30
SEG={'DISC':('1900-01-01','2014-12-31'),'VAL':('2015-01-01','2020-12-31'),'HOLD':('2021-01-01','2026-12-24')}
HOLDLOG=ROOT/'research/validation/holdout_access.jsonl'
SP={**{s:2 for s in 'SPY EFA EEM IWM IEF TLT SHY BIL GLD LQD HYG TIP DIA MDY AGG VNQ XLB XLE XLF XLI XLK XLP XLU XLV XLY'.split()}}
LEV={'UPRO','SOXL','SOXS','TECL','TECS','FAS','FAZ','LABU','TNA','TZA','ERX','ERY','SSO','TMF','TMV','SPXU','SVXY','VXX','VIXY'}
def half(s):return (6 if s in LEV else SP.get(s,4))/1e4
def load(s):
    assert s not in BAN
    r=json.loads((RAW/f"{s.replace('^','_')}.json").read_text())['chart']['result'][0]
    g=r['meta'].get('gmtoffset',-18000);q=r['indicators']['quote'][0];o={}
    div={}
    for d in r.get('events',{}).get('dividends',{}).values():
        k=(dt.datetime(1970,1,1)+dt.timedelta(seconds=d['date']+g)).date().isoformat();div[k]=div.get(k,0)+d['amount']
    for i,t in enumerate(r['timestamp']):
        b=[q[k][i] for k in('open','high','low','close','volume')]
        if None in b[:4] or b[3]<=0 or b[0]<=0:continue
        k=(dt.datetime(1970,1,1)+dt.timedelta(seconds=t+g)).date().isoformat()
        o[k]=b[:4]+[b[4] or 0,div.get(k,0.)]
    return o
DAYS=sorted(d for d in load('SPY') if d<='2026-12-24');IX={d:i for i,d in enumerate(DAYS)};D=np.array(DAYS);T=len(D)
YEARFRAC=np.array([int(x[:4]) for x in D]);MON=np.array([int(x[5:7]) for x in D])
def panel(syms):
    A=np.full((T,len(syms),6),np.nan)
    for j,s in enumerate(syms):
        for d,b in load(s).items():
            if d in IX:A[IX[d],j]=b
    P=dict(O=A[...,0],H=A[...,1],L=A[...,2],C=A[...,3],V=A[...,4],DV=np.nan_to_num(A[...,5]),syms=list(syms))
    pc=np.vstack([np.full((1,len(syms)),np.nan),P['C'][:-1]])
    P['on']=(P['O']+(1-WHT)*P['DV'])/pc-1;P['id']=P['C']/P['O']-1
    r=(P['C']+(1-WHT)*P['DV'])/pc-1;P['r']=r
    x=np.where(np.isnan(r),0,r);tr=np.cumprod(1+x,0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr  # after-tax total-return index
    return P
def rets(P,n):
    x=np.full(P['TR'].shape,np.nan);x[n:]=P['TR'][n:]/P['TR'][:-n]-1;return x
def roll(x,n,fn):
    o=np.full(x.shape,np.nan);o[n-1:]=fn(np.lib.stride_tricks.sliding_window_view(x,n,axis=0),axis=-1);return o
MEND=np.append(MON[1:]!=MON[:-1],False)   # t is the last session of its month (calendar known in advance)
DOW=np.array([dt.date.fromisoformat(x).weekday() for x in D])
WEND=np.append(DOW[1:]<DOW[:-1],False)
def sim(P,W,cap,plan='fixed',mult=1.,delay=0,lev=None,band=.05):
    """W[t]: target weights decided at close t (row of NaN = no change), traded at open t+1+delay. cap = USD capital. Returns net, gross daily, turnover, trades."""
    N=W.shape[1];hs=np.array([half(s) for s in P['syms']]);fee=1.00 if plan=='fixed' else .45
    on,idr=np.nan_to_num(P['on']),np.nan_to_num(P['id']);ok=~np.isnan(P['O'])
    if lev is not None:on,idr=on*lev,idr*lev
    h=np.zeros(N);cash=1.;net=np.zeros(T);gross=np.zeros(T);turn=np.zeros(T);trades=[];ent=np.zeros(N);acc=np.zeros(N);t0=np.zeros(N,int);exp=np.zeros(T);buy=np.zeros(N)
    for t in range(1,T):
        e0=cash+h.sum();h=h*(1+on[t]);c=0.
        k=t-1-delay
        if k>=0 and not np.isnan(W[k]).all():
            e=cash+h.sum();w=np.where(ok[t],np.nan_to_num(W[k]),0);tg=w*e;d=tg-h
            d=np.where((np.abs(d)<band*e)&(tg>0)&(h>0),0,d)
            for j in np.nonzero(np.abs(d)>1e-9)[0]:
                usd=abs(d[j])*cap/max(e,1e-9);cc=mult*(min(fee,.01*usd)/cap*e+hs[j]*abs(d[j]));c+=cc
                if h[j]<=1e-12 and d[j]>0:ent[j]=buy[j]=d[j];acc[j]=-cc;t0[j]=t
                else:
                    acc[j]-=cc
                    if h[j]+d[j]<=1e-12:trades.append((t0[j],t,j,(acc[j]+h[j]-ent[j])/buy[j]))  # P&L over total money put in; ent = net flow
                    else:ent[j]+=d[j];buy[j]+=max(d[j],0)
            turn[t]=np.abs(d).sum()/e;cash-=d.sum()+c;h=h+d
        h=h*(1+idr[t]);e1=cash+h.sum();net[t]=e1/e0-1;gross[t]=(e1+c)/e0-1;exp[t]=h.sum()/e1
    return dict(net=net,gross=gross,turn=turn,trades=trades,exp=exp)
_spy=panel(['SPY']);SPY=np.nan_to_num(_spy['r'][:,0])
_irx=load('^IRX');RF=np.zeros(T);_v=0.
for i,d in enumerate(DAYS):
    RF[i]=_v/100/252;_v=_irx[d][3] if d in _irx else _v
def nw(X,e,L):
    u=X*e[:,None];S=u.T@u
    for k in range(1,L+1):
        g=u[k:].T@u[:-k];S+=(1-k/(L+1))*(g+g.T)
    B=np.linalg.inv(X.T@X);return B@S@B
def alpha(x,m,L=10):
    X=np.column_stack([np.ones(len(x)),m]);b=np.linalg.lstsq(X,x,rcond=None)[0];e=x-X@b;V=nw(X,e,L);return b[0]*252,b[0]/math.sqrt(V[0,0]),b[1]
def seg(name,start=None,unlock=None):
    a,z=SEG[name]
    if name=='HOLD':
        assert unlock,'holdout is locked'
        with open(HOLDLOG,'a') as f:f.write(json.dumps({'utc':dt.datetime.now(dt.timezone.utc).isoformat(),'candidate':unlock})+'\n')
    m=(D>=a)&(D<=z)
    if start is not None:m&=np.arange(T)>=start
    return m
def stats(res,m):
    x=res['net'][m];g=res['gross'][m];n=len(x);q=np.cumprod(1+x);dd=(q/np.maximum.accumulate(q)-1).min();ex=x-RF[m]
    a,t,b=alpha(ex,SPY[m]-RF[m]);ga,gt,_=alpha(g-RF[m],SPY[m]-RF[m])
    key=YEARFRAC[m]*100+MON[m];mo=np.array([np.prod(1+x[key==k])-1 for k in np.unique(key)])
    idx=np.nonzero(m)[0];tr=np.array([z[3] for z in res['trades'] if idx[0]<=z[0]<=idx[-1]])
    s=ex.std();dn=np.sqrt((np.minimum(ex,0)**2).mean())
    return dict(yrs=round(n/252,1),cagr=100*(q[-1]**(252/n)-1),gcagr=100*(np.prod(1+g)**(252/n)-1),sharpe=ex.mean()/s*252**.5 if s else 0,sortino=ex.mean()/dn*252**.5 if dn else 0,
      dd=100*dd,pf=mo[mo>0].sum()/-mo[mo<0].sum() if (mo<0).any() else np.inf,alpha=100*a,t=t,beta=b,galpha=100*ga,gt=gt,turn=res['turn'][m].sum()/n*252,exp=100*res['exp'][m].mean(),
      ntr=len(tr),tr=100*tr.mean() if len(tr) else np.nan,win=100*(tr>0).mean() if len(tr) else np.nan)
def fmt(s):return f"{s['yrs']:4.1f}y CAGR {s['cagr']:+6.2f} (gross {s['gcagr']:+6.2f}) Sh {s['sharpe']:+.2f} PF {s['pf']:.2f} DD {s['dd']:5.0f} alpha {s['alpha']:+6.2f} t{s['t']:+.1f} beta {s['beta']:.2f} | gross a t{s['gt']:+.1f} | turn {s['turn']:5.1f}/y exp {s['exp']:3.0f}% trades {s['ntr']:4d} avg {s['tr']:+.2f}% win {s['win']:.0f}%"

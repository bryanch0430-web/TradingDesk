"""engine.alpha / nw / stats against statsmodels and an independent pandas version."""
import _env,json,math,numpy as np,pandas as pd,statsmodels.api as sm
e=_env.e
def smt(x,m,L,corr):
    r=sm.OLS(x,sm.add_constant(m)).fit(cov_type='HAC',cov_kwds=dict(maxlags=L,use_correction=corr));return r.params[0]*252,r.tvalues[0],r.params[1]
P=e.panel(['XLE','TLT','EWJ','GLD','IWM']);worst=0
print('A. alpha(): engine vs statsmodels HAC (Bartlett)')
for g in('DISC','VAL'):
    for j,s in enumerate(P['syms']):
        m=e.seg(g)&~np.isnan(P['r'][:,j]);x=P['r'][m,j]-e.RF[m];b=e.SPY[m]-e.RF[m]
        for L in(10,21):
            a=e.alpha(x,b,L);u=smt(x,b,L,False);c=smt(x,b,L,True);worst=max(worst,max(abs(p-q) for p,q in zip(a,u)))
            if L==10:print(f'  {g:4s} {s:4s} n={m.sum()} engine a={100*a[0]:+.3f}% t={a[1]:+.4f} b={a[2]:.4f} | sm no corr t={u[1]:+.4f} | sm n/(n-k) corr t={c[1]:+.4f}')
print('  largest absolute difference to use_correction=False over all cells: %.2e'%worst)
rng=np.random.default_rng(0);w2=0
for _ in range(200):
    n=int(rng.integers(60,2000));m=rng.standard_t(4,n)*.01;x=.5*m+rng.standard_t(3,n)*.01;L=int(rng.integers(0,30));a=e.alpha(x,m,L);u=smt(x,m,L,False);w2=max(w2,abs(a[1]-u[1]),abs(a[0]-u[0]))
print('  200 random synthetic series, lags 0-29: largest difference %.2e'%w2)
print('\nB. stats(): engine vs independent pandas version (single ETFs, buy and hold, no cost)')
for g in('DISC','VAL'):
    for j,s in enumerate(P['syms']):
        r=np.nan_to_num(P['r'][:,j]);st=np.nonzero(~np.isnan(P['r'][:,j]))[0][0];M=e.seg(g,st);z=e.stats(dict(net=r,gross=r,turn=r*0,trades=[],exp=r*0+1),M)
        d=pd.DatetimeIndex(pd.to_datetime(e.D[M]));x=pd.Series(r[M],d);rf=pd.Series(e.RF[M],d);ex=x-rf;v=(1+x).cumprod();yrs=(d[-1]-d[0]).days/365.25
        dd1=(v/v.cummax()-1).min();v0=np.r_[1.,v.values];dd0=(v0/np.maximum.accumulate(v0)-1).min();mo=(1+x).resample('ME').prod()-1
        me=mo-((1+rf).resample('ME').prod()-1)
        q=dict(cagr=100*(v.iloc[-1]**(252/len(x))-1),sharpe=ex.mean()/ex.std(ddof=1)*252**.5,sortino=ex.mean()/math.sqrt((ex.clip(upper=0)**2).mean())*252**.5,dd=100*dd1,pf=mo[mo>0].sum()/-mo[mo<0].sum())
        print(f"  {g:4s} {s:4s} max diff {max(abs(q[k]-z[k]) for k in q):.1e} | CAGR 252/n {z['cagr']:+.2f} vs calendar years {100*(v.iloc[-1]**(1/yrs)-1):+.2f} | DD {z['dd']:.2f} vs with start equity {100*dd0:.2f} | PF {z['pf']:.2f}, PF of months in excess of T-bills {me[me>0].sum()/-me[me<0].sum():.2f}")
print('\nC. Profit factor of doing nothing clever (SPY buy and hold), threshold is 1.20')
b=dict(net=e.SPY,gross=e.SPY,turn=e.SPY*0,trades=[],exp=e.SPY*0+1)
for g in('DISC','VAL'):print('  ',g,'PF %.2f'%e.stats(b,e.seg(g))['pf'])
print('\nD. Risk-free: ^IRX is a bank-discount yield; engine uses y/252, lagged one day')
for y in(1,3,5):
    disc=y/100;p=1-disc*91/360;be=(1/p)**(365/91)-1;print(f'   quoted {y}%: engine compounds to {100*((1+disc/252)**252-1):.3f}% a year, true bill return {100*be:.3f}%')
irx=e.load('^IRX');i=5000;print('   lag check: RF[t]*25200 = %.4f, ^IRX close of t-1 = %.4f'%(e.RF[i]*25200,irx[e.DAYS[i-1]][3]))
for g in('DISC','VAL'):
    m=e.seg(g);print('  ',g,'mean T-bill rate used %.2f%% a year'%(e.RF[m].mean()*25200))

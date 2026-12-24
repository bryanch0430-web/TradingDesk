from common import *
from math import erf,sqrt
P={'M1 ridge':np.load('P_ridge.npy'),'M2 trees':np.load('P_gbt.npy'),'M3 GRU':np.mean([np.load(f'P_gru{i}.npy') for i in range(3)],0)}
s0=np.searchsorted(D,'2010-01-01');CO=.0073
def nw(x,l=0):
    x=np.asarray(x);n=len(x);e=x-x.mean();v=(e@e)/n+2*sum((1-k/(l+1))*(e[k:]@e[:-k])/n for k in range(1,l+1));return x.mean()/sqrt(v/n)
pv=lambda t:.5*(1-erf(t/sqrt(2)))
def run(p,off,cost=CO,shift=0):
    o=[]
    for t in range(s0+off,T-1-H,H):
        q=p[t-shift].copy();q[~np.isfinite(R[t])]=np.nan
        if np.isnan(q).all():continue
        j=np.nanargmax(q);av=np.nanmean(R[t])
        o.append((yr[t],q[j]>CO,R[t,j]-cost,R[t,j]-av,R[t,j]))
    return np.array(o,float)
print('avg fund 5d gross %.3f%%'%(100*np.nanmean([np.nanmean(R[t]) for t in range(s0,T-1-H)])))
for n,p in P.items():
    v=np.isfinite(p)&np.isfinite(R);ic=[np.corrcoef(p[t][v[t]],R[t][v[t]])[0,1] for t in range(s0,T-6) if v[t].sum()>=5]
    print('==',n,'cross-sectional corr %.4f (t %.1f)'%(np.mean(ic),nw(ic,5)))
    for off in range(5):
        a=run(p,off);b=a[a[:,1]>0];sp=[(b[(b[:,0]>=l)&(b[:,0]<=h)]) for l,h in((2010,2015),(2016,2020),(2021,2026))]
        print(' day',off,'trades',len(b),'net %.2f%% (t %.1f)'%(100*b[:,2].mean(),nw(b[:,2])),'vs avg fund %.2f%% (t %.1f p %.4f)'%(100*b[:,3].mean(),nw(b[:,3]),pv(nw(b[:,3]))),'by period vs avg',['%.2f'%(100*q[:,3].mean()) for q in sp],'net',['%.2f'%(100*q[:,2].mean()) for q in sp],'cost x2 net %.2f'%(100*(b[:,2]-CO).mean()))
# R4: daily account curve, UPRO, open-to-open
def curve(pos,ret,w=1.,cost=CO):
    eq=1.;pk=1.;dd=0;rs=[];pr=0;sw=0
    for q,r in zip(pos,ret):
        x=w*q*r-(w*cost/2 if q!=pr else 0);sw+=q!=pr;pr=q;eq*=1+x;pk=max(pk,eq);dd=min(dd,eq/pk-1);rs.append(x)
    rs=np.array(rs);return eq**(252/len(rs))-1,rs.std()*sqrt(252),rs.mean()/rs.std()*sqrt(252),dd,sw
u=up[:,0];ro=RO[1:,:]/RO[:-1,:]-1
for a0,a1 in(('2010-01-01','2026-12-31'),('2010-01-01','2015-12-31'),('2016-01-01','2020-12-31'),('2021-01-01','2026-12-31')):
    i=[t for t in range(s0,T-2) if a0<=days[t]<=a1];out=[]
    for off in range(5):
        pos=np.zeros(T);c=0
        for t in range(s0,T):
            if (t-s0)%5==off:c=u[t]
            pos[t]=c
        out.append(curve([pos[t] for t in i],[ro[t+1,0] for t in i]))
    out=np.array(out);w=np.array([curve([pos[t] for t in i],[ro[t+1,0] for t in i],w=.25)])
    h=curve([1]*len(i),[ro[t+1,0] for t in i])
    f=lambda z:'yr %.1f%% vol %.0f%% ratio %.2f maxDD %.0f%% switches %d'%(100*z[0],100*z[1],z[2],100*z[3],z[4])
    print(a0[:4],a1[:4],'| R4',f(out.mean(0)),'| hold',f(h),'| R4 at 25% of account',f(w[0]))

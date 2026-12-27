import json,math,numpy as np,engine as e,strategies as s
from statistics import NormalDist
ND=NormalDist();T=e.T
def rpU(U,n=60,tr=None,eq=False):
    P=s.pan(U);v=e.roll(P['r'],n,np.std);m=e.roll(P['TR'],tr,np.mean) if tr else None;W=s.blank(P)
    for t in np.nonzero(e.MEND&~np.isnan(v).any(1))[0]:
        w=np.ones(len(U)) if eq else 1/v[t];w=w/w.sum()
        if tr:
            if np.isnan(m[t]).any():continue
            w=np.where(P['TR'][t]>m[t],w,0)
        W[t]=w
    return P,W
def fixedw(U,w):
    P=s.pan(U);W=s.blank(P);W[np.nonzero(e.MEND&~np.isnan(P['C']).any(1))[0]]=w;return P,W
S3="SPY TLT GLD".split();H=None;R={}
def go(lab,PW,cap=3840,**k):
    r=e.sim(PW[0],PW[1],cap,**k);z=e.stats(r,H);R[lab]=z;print(f"{lab:34s} {e.fmt(z).split(' | gross')[0]}");return r
if __name__=='__main__':
    H=e.seg('HOLD',unlock='F01+F02');f1,f2=rpU(S3),rpU(S3,tr=200)
    a=go('F01 主要',f1);b=go('F02 主要',f2);spy=dict(net=e.SPY,gross=e.SPY,turn=e.SPY*0,trades=[],exp=e.SPY*0+1);z=e.stats(spy,H);R['SPY']=z;print('SPY 買入持有'.ljust(32),e.fmt(z).split(' | gross')[0])
    go('對照 固定 1/3',rpU(S3,eq=True));go('對照 60/40',fixedw(['SPY','IEF'],[.6,.4]))
    for l,f in(('F01',f1),('F02',f2)):
        go(l+' 帳戶 HK$10k Fixed',f,1280);go(l+' 帳戶 HK$10k Tiered',f,1280,plan='tiered')
        for m in(1.25,1.5,2):go(f'{l} 成本 {m}x',f,mult=m)
        go(l+' 延遲一日',f,delay=1)
        o=dict(e.SP);e.SP.update({k:12 for k in S3});go(l+' 滑價 +10bps',f);e.SP.update(o)
        tr=200 if l=='F02' else None
        go(l+' 8 檔資產',rpU(s.MA8,tr=tr),1280*8);go(l+' 10 檔資產',rpU(s.MA10,tr=tr),12800)
        for x in S3:go(f'{l} 去掉 {x}',rpU([y for y in S3 if y!=x],tr=tr),2560)
    key=e.YEARFRAC*100+e.MON;rng=np.random.default_rng(1)
    J=[json.load(open(e.ROOT/f'research/results/round{i}.json')) for i in(1,2)];sr=[x[7]['sharpe']/252**.5 for q in J for x in q if x[6]=='DISC' and x[3]=='fixed' and x[4]==1 and x[5]==0]
    N=57+220+len(sr);sd=np.std(sr);g=.5772;E0=sd*((1-g)*ND.inv_cdf(1-1/N)+g*ND.inv_cdf(1-1/(N*math.e)));print('試驗數',N,'期望最大年化 Sharpe %.2f'%(E0*252**.5))
    ps=[]
    for l,r in(('F01',a),('F02',b),('SPY',spy)):
        x=r['net'][H];ex=x-e.RF[H];n=len(x);sh=ex.mean()/ex.std();q=(ex-ex.mean())/ex.std();k3,k4=(q**3).mean(),(q**4).mean()
        dsr=ND.cdf((sh-E0)*math.sqrt(n-1)/math.sqrt(1-k3*sh+(k4-1)/4*sh*sh));B=[]
        for _ in range(2000):
            i=(rng.integers(0,n,n//21+1)[:,None]+np.arange(21)).ravel()[:n]%n;y=ex[i];B.append(y.mean()/y.std()*252**.5)
        kk=key[H];mo=np.array([np.prod(1+x[kk==u])-1 for u in np.unique(kk)]);best=np.sort(mo)[:-5]
        yr={int(y):round(100*(np.prod(1+x[e.YEARFRAC[H]==y])-1),1) for y in np.unique(e.YEARFRAC[H])}
        v=e.roll(e.SPY[:,None],20,np.std)[:,0];hv=np.r_[False,v[:-1]>np.nanmedian(v)][H]
        print(l,'Sharpe 95%% [%.2f, %.2f] P(Sharpe>0)=%.3f DSR=%.2f | 去掉最好 5 個月後年化 %.1f%% | 高波幅年化 %.1f%% 低波幅 %.1f%% |'%(*np.percentile(B,[2.5,97.5]),np.mean(np.array(B)>0),dsr,100*(np.prod(1+best)**(12/len(mo))-1),252e2*x[hv].mean(),252e2*x[~hv].mean()),yr)
        if l!='SPY':ps.append((1-ND.cdf(R[l+' 主要']['t']),l))
    ps.sort();h=0
    for i,(p,l) in enumerate(ps):
        h=max(h,min(1,p*(2-i)));z=R[l+' 主要'];ok=[z['sharpe']>=1,z['pf']>=1.2,z['dd']>=-25,h<.05,R[l+' 成本 2x']['cagr']>0];print(l,'Holm p %.3f'%h,'| Sharpe/PF/DD/alpha/2x成本',ok,'=>','PASS' if all(ok) else 'FAIL')
    for nm in('DISC','VAL','H'):
        m=H if nm=='H' else e.seg(nm,start=3000);m=m&(np.arange(T)>=e.IX['2005-11-01']);X=np.column_stack([np.ones(m.sum()),a['net'][m]-e.RF[m]]);y=b['net'][m]-e.RF[m];c=np.linalg.lstsq(X,y,rcond=None)[0];V=e.nw(X,y-X@c,10);print('F02 對 F01 的增量 alpha',nm,'%+.2f%% t%+.1f'%(252e2*c[0],c[0]/V[0,0]**.5))
    json.dump(R,open(e.ROOT/'research/results/holdout_F01_F02.json','w'),default=float,ensure_ascii=False)

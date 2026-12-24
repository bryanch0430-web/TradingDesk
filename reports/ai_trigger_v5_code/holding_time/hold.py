import json,sys,numpy as np,pandas as pd
M=sys.argv[1];F=dict(UPRO='SPY',SOXL='SMH',TECL='XLK',FAS='XLF',LABU='XBI',TNA='IWM',ERX='XLE')
L=lambda d,s:json.load(open(f'{M}/{d}/{s}.json'))['bars']
days=[b[0] for b in L('idx','SPY')];T=len(days);pos={d:i for i,d in enumerate(days)};D=np.array(days)
def arr(d,s):
    a=np.full((T,4),np.nan)
    for b in L(d,s):a[pos[b[0]]]=b[1:5]
    return a
K=60;EX=['C0','O1','C1','C2','C4','C9','C19'];H=dict(C0=0,O1=1,C1=1,C2=2,C4=4,C9=9,C19=19);COST=[.0075,.011,.02]
rows=[];curve=[]
for f,u in F.items():
    A=arr('lev',f);O,Hi,Lo,C=A.T;I=pd.Series(arr('idx',u)[:,3])
    up=np.where(I.rolling(200).mean().notna(),(I>I.rolling(200).mean()),np.nan).astype(float)
    r=C[1:]/C[:-1]-1;sd=pd.Series(np.r_[np.nan,r]).rolling(20).std().values
    for t in range(1,T-19):
        if D[t]<'2010-01-04' or not np.isfinite([up[t-1],sd[t-1],O[t],C[t+19]]).all():continue
        q=dict(fund=f,t=t,up=int(up[t-1]),sd=sd[t-1])
        for e in EX:
            h=H[e];q[e]=(O[t+1] if e=='O1' else C[t+h])/O[t]-1
        for m in(1,2):
            lev=O[t]*(1-m*sd[t-1]);hit=None
            for j in range(20):
                if j and O[t+j]<=lev:hit=(j,O[t+j],'o');break
                if Lo[t+j]<=lev:hit=(j,lev,'i');break
            for e in EX:
                h=H[e];last=0 if e=='O1' else h
                if hit and hit[0]<=last:q[f'{e}s{m}']=hit[1]/O[t]-1;q[f'{e}n{m}']=hit[0]+1;q[f'{e}h{m}']=1
                else:q[f'{e}s{m}']=q[e];q[f'{e}n{m}']=1 if e=='O1' else h+1;q[f'{e}h{m}']=0
        rows.append(q);c=np.full(K+1,np.nan);z=C[t:t+K+1]/O[t]-1;c[:len(z)]=z;curve.append(c)
X=pd.DataFrame(rows);X['date']=D[X.t];Y=np.array(curve)
per=np.where(X.date<'2016',0,np.where(X.date<'2021',1,2));PN=['2010-15','2016-20','2021-26']
t0=X.t.min();N=X.t.max()-t0+1;ti=(X.t-t0).values
def nw(g,L):
    v=g@g
    for l in range(1,L+1):v+=2*(1-l/(L+1))*(g[l:]@g[:-l])
    return np.sqrt(max(v,0))
def infl(v,m):   # per-date influence of a masked mean
    mu=v[m].mean();return mu,np.bincount(ti[m],v[m]-mu,N)/m.sum()
def st(v,m,h):
    mu,g=infl(v,m);return mu,nw(g,max(5,2*h))
S={'above':(X.up==1).values,'below':(X.up==0).values,'all':np.ones(len(X),bool)}
P=[np.ones(len(X),bool)]+[per==i for i in range(3)]
out=[];pr=lambda *a:(print(*a),out.append(' '.join(map(str,a))))
pr('fund-days',len(X),'dates',X.t.nunique(),X.date.min(),X.date.max(),'entries by state',{k:int(v.sum()) for k,v in S.items()},'by period',np.bincount(per).tolist())
pr('per fund',X.groupby('fund').date.agg(['min','max','count']).to_string());assert X[EX].notna().all().all() and not X.duplicated(['fund','t']).any()
# (d3) yardstick: basket intraday / overnight means
OC=[];CO=[]
for f in F:
    A=arr('lev',f);OC.append(A[:,3]/A[:,0]-1);CO.append(np.r_[A[1:,0]/A[:-1,3]-1,np.nan])
ds=np.zeros(T,bool);ds[X.t.unique()]=1;dper=np.where(D<'2016',0,np.where(D<'2021',1,2))
oc,co=np.nanmean(OC,0),np.nanmean(CO,0);YS=[(oc[s].mean(),co[s].mean()) for s in[ds]+[ds&(dper==i) for i in range(3)]]
pr('basket mean open-close, close-open (%): pooled, 3 periods',[(round(a*100,3),round(b*100,3)) for a,b in YS])
rng=np.random.default_rng(1);B=40;R=2000;st0=rng.integers(0,N,(R,int(np.ceil(N/B))));IX=((st0[...,None]+np.arange(B))%N).reshape(R,-1)[:,:N]
pd.set_option('display.width',250,'display.max_columns',40,'display.max_rows',500)
for s in S:
    tab=[]
    for e in EX:
        v=X[e].values;m=S[s];h=H[e];g,se=st(v,m,h);n=v[m]-.011
        a=np.bincount(ti[m],n,N);c=np.bincount(ti[m],minlength=N).astype(float);bs=a[IX].sum(1)/c[IX].sum(1)
        w=dict(exit=e,N=int(m.sum()),gross=g*100,se=se*100,**{f'net{int(x*1e4)}':(g-x)*100 for x in COST},**{f't{int(x*1e4)}':(g-x)/se for x in COST},boot_lo=np.quantile(bs,.025)*100,boot_hi=np.quantile(bs,.975)*100,
          **{f'win{int(x*1e4)}':(v[m]>x).mean()*100 for x in COST},p5=np.quantile(v[m],.05)*100,worst=v[m].min()*100,net_per_sess=(g-.011)*100/(h+1 if e!='O1' else 1))
        sess=1 if e=='O1' else h+1;ys=sess*YS[0][0]+h*YS[0][1];w['yard']=ys*100
        mu,gi=infl(v,m);ma,ga=infl(v,S['all']);w['d2']=(mu-ma)*100;w['d2_t']=(mu-ma)/nw(gi-ga,max(5,2*h)) if s!='all' else np.nan
        bk=X.groupby('t')[e].transform('mean').values;b=np.cov(v,bk)[0,1]/bk.var(ddof=1);x1,s1=st(v-b*bk,m,h);w['d1']=x1*100;w['d1_t']=x1/s1
        tab.append(w)
    pr(f'\n== state {s}, pooled, no stop (%)');pr(pd.DataFrame(tab).round(2).to_string(index=False))
    tab=[]
    for e in EX:
        for i in range(3):
            m=S[s]&P[i+1];v=X[e].values;g,se=st(v,m,H[e]);sess=1 if e=='O1' else H[e]+1
            tab.append(dict(exit=e,period=PN[i],N=int(m.sum()),gross=g*100,se=se*100,net75=(g-.0075)*100,net110=(g-.011)*100,net200=(g-.02)*100,t75=(g-.0075)/se,t110=(g-.011)/se,t200=(g-.02)/se,win110=(v[m]>.011).mean()*100,p5=np.quantile(v[m],.05)*100,worst=v[m].min()*100,yard=(sess*YS[i+1][0]+H[e]*YS[i+1][1])*100))
    pr(f'\n== state {s}, by period, no stop (%)');pr(pd.DataFrame(tab).round(2).to_string(index=False))
    tab=[]
    for mm in(1,2):
        for e in EX:
            for i in range(4):
                m=S[s]&P[i];v=X[f'{e}s{mm}'].values;g,se=st(v,m,H[e]);df=v-X[e].values;d,sd_=st(df,m,H[e]);k=X[f'{e}n{mm}'].values[m].mean()
                tab.append(dict(stop=mm,exit=e,period=(['pooled']+PN)[i],gross=g*100,net110=(g-.011)*100,t110=(g-.011)/se,vs_nostop=d*100,vs_t=d/sd_ if sd_ else np.nan,hit=X[f'{e}h{mm}'].values[m].mean()*100,win110=(v[m]>.011).mean()*100,p5=np.quantile(v[m],.05)*100,worst=v[m].min()*100,sess=k,net_per_sess=(g-.011)*100/k))
    pr(f'\n== state {s}, with stop (%)');pr(pd.DataFrame(tab).round(2).to_string(index=False))
pr('\n== (a) break-even holding, close exits k=0..60: first k / stays above for all later k / first k with mean-2SE>=cost')
for s in S:
    for i in range(4):
        mu=[];lo=[]
        for k in range(K+1):
            m=S[s]&P[i]&np.isfinite(Y[:,k]);a,b=st(np.nan_to_num(Y[:,k]),m,k);mu.append(a);lo.append(a-2*b)
        mu,lo=np.array(mu),np.array(lo);z=[]
        for c in COST:
            q=np.flatnonzero(mu>=c);w=np.flatnonzero(lo>=c);z.append((c*100,int(q[0]) if len(q) else None,bool(len(q) and (mu[q[0]:]>=c).all()),int(w[0]) if len(w) else None))
        pr(s,(['pooled']+PN)[i],z,'mean k=0,5,10,19,30,40,60',np.round(mu[[0,5,10,19,30,40,60]]*100,2))
oc=X.C0;pr('\nopen-to-close sd %',round(oc.std()*100,2),'1.10% as share of sd',round(.011/oc.std(),2),'share moving > +1.1%',round((oc>.011).mean()*100,1))
i=X[EX].idxmin();pr('worst trades',[(e,X.fund[j],X.date[j],round(X[e][j]*100,1)) for e,j in i.items()])
# checks
r=np.random.default_rng(7);bad=0
for j in r.choice(len(X),300,replace=False):
    q=X.loc[j];f=q.fund;b=[x for x in L('lev',f)];u=[x for x in L('idx',F[f]) if x[0]<q.date];assert max(x[0] for x in u)<q.date
    c=[x[4] for x in u][-200:];i=[x[0] for x in b].index(q.date);cc=[x[4] for x in b[i-21:i]];s=np.std([cc[z+1]/cc[z]-1 for z in range(20)],ddof=1)
    ok=int(c[-1]>sum(c)/200)==q.up and abs(s-q.sd)<1e-9
    for e in EX:
        ok&=abs((b[i+1][1] if e=='O1' else b[i+H[e]][4])/b[i][1]-1-q[e])<1e-9
        for m in(1,2):
            lv=b[i][1]*(1-m*s);x=None
            for z in range((0 if e=='O1' else H[e])+1):
                if b[i+z][3]<=lv:x=min(b[i+z][1],lv);break
            if x is None:x=b[i+1][1] if e=='O1' else b[i+H[e]][4]
            ok&=abs(x/b[i][1]-1-q[f'{e}s{m}'])<1e-9
    bad+=not ok
pr('slow recomputation of 300 random trades (state from bars before t only, exits, stops): mismatches',bad)
for f in F:
    C=arr('lev',f)[:,3];z=np.abs(C[1:]/C[:-1]-1);pr(f,'moves >40% since 2010',[(D[i+1],round(C[i+1]/C[i]-1,3)) for i in np.flatnonzero(z>.4) if D[i+1]>='2010'])
open('results.txt','w',encoding='utf8').write('\n'.join(out))

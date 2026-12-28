"""Size of the E01 test function (copied by syntax tree from e01_analyse.py, which must not be imported because it writes files).
Null data: no signal at all. Bartlett kernel with lag h-1 on h-day overlapping returns."""
import ast,math,numpy as np,time,warnings;warnings.filterwarnings('ignore');t0=time.time()
W='C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/research/experiments/e01_analyse.py'
f=[n for n in ast.parse(open(W,encoding='utf-8').read()).body if isinstance(n,ast.FunctionDef) and n.name=='test'];ns={'np':np,'math':math};exec(compile(ast.Module(f,[]),'e01','exec'),ns);test=ns['test']
rng=np.random.default_rng(7);T,N=1511,32
def test2(x,m,h,win,L):  # same statistic, longer lag
    w=win[:,None]&~np.isnan(x);b=np.nanmean(np.where(w,x,np.nan),0);y=np.where(w&m,x-b,0);n=(w&m).sum();mu=y.sum()/n;v=np.where(w&m,y-mu,0).sum(1);s=(v*v).sum()
    for k in range(1,L+1):s+=2*(1-k/(L+1))*(v[k:]*v[:-k]).sum()
    return mu/(math.sqrt(max(s,1e-30))/n)
if __name__=='__main__':
    print('theory for an always-on signal: SE understated by sqrt((2h^2+1)/(3h^2)) ->',{h:round(math.sqrt((2*h*h+1)/(3*h*h)),3) for h in(3,5,10,20)})
    print('share of |t|>1.96 (nominal 5%) and sd of t')
    for lab,kind in(('independent random alerts, 5% of days','iid'),('market-wide alerts, clustered in time','clu')):
        for h in(1,5,10,20):
            q=[];q2=[]
            for _ in range(400):
                m0=.01*rng.standard_normal((T,1));r=m0+.012*rng.standard_normal((T,N));c=np.vstack([np.zeros((1,N)),np.cumsum(r,0)]);x=np.full((T,N),np.nan);x[:T-h]=c[h+1:]-c[1:T-h+1]
                if kind=='iid':A=rng.random((T,N))<.05
                else:
                    s=np.zeros(T,bool);i=0
                    while i<T:i+=int(rng.integers(20,120));s[i:i+int(rng.integers(5,25))]=True;i+=25
                    A=s[:,None]&(rng.random((T,N))<.6)
                win=np.ones(T,bool);z=test(x,A,h,win);q.append(z[3]);q2.append(test2(x,A,h,win,3*h))
            q,q2=np.array(q),np.array(q2);print(f'  {lab:42s} h={h:2d}: engine lag h-1 -> {100*(abs(q)>1.96).mean():4.1f}% sd {q.std():.2f} | lag 3h -> {100*(abs(q2)>1.96).mean():4.1f}% sd {q2.std():.2f}',flush=True)
    print('%.0f s'%(time.time()-t0))

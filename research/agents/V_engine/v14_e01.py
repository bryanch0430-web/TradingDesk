"""Alert test E01: t of the project's own test() when the real 2015-2020 alerts of the 32 country/sector funds are shifted in time by a common random offset (no link left). Also alerts in the last 20 sessions of 2020."""
from env import *
import ast,math,time
from concurrent.futures import ProcessPoolExecutor
import e01_signals as g
src=(W/'research/experiments/e01_analyse.py').read_text(encoding='utf8');ns=dict(np=np,math=math);exec(compile(ast.Module([n for n in ast.parse(src).body if isinstance(n,ast.FunctionDef) and n.name=='test'],[]),'t','exec'),ns);test=ns['test']
a0,a1=e.IX['2015-01-02'],e.IX['2020-12-31']+1
def one(s):
    b=e.load(s);d=[x for x in sorted(b) if '2014-01-01'<=x<='2020-12-31'];q=g.Decimal('0.0001');B=[g.Bar(g.dt.date.fromisoformat(x),*[g.Decimal(v).quantize(q) for v in b[x][:4]],g.Decimal(int(b[x][4]))) for x in d];o=np.zeros(e.T,bool);oo=np.zeros(e.T,bool)
    for i in range(206,len(B)):
        if d[i]<'2015-01-01':continue
        r=g.K['analyze'](B[i-205:i+1]);al=r['alerts'] if r else [];o[e.IX[d[i]]]=any(z['bias']=='BULL' for z in al);oo[e.IX[d[i]]]=any(z['bias'] in('BULL','BEAR') for z in al)
    return o,oo
if __name__=='__main__':
    t0=time.time()
    with ProcessPoolExecutor(6) as ex:R=list(ex.map(one,g.NEW+g.LEV))
    n=len(g.NEW);bull=np.stack([x[0] for x in R[:n]],1);anyb=np.stack([x[1] for x in R],1)
    print('fund-days with a BULL alert, country and sector funds',int(bull.sum()),'= %.0f%% of days'%(100*bull[a0:a1].mean()),'| alerts (BULL or BEAR) in the last 20 sessions of 2020: country/sector',int(anyb[a1-20:a1,:n].sum()),'leveraged list',int(anyb[a1-20:a1,n:].sum()))
    P=e.panel(g.NEW);C=P['TR'];T=e.T;win=np.zeros(T,bool);win[a0:a1]=True;rng=np.random.default_rng(2)
    for h in(1,20):
        x=np.full(C.shape,np.nan);x[:T-h]=(1+P['id'][1:T-h+1])*(C[h:]/C[1:T-h+1])-1;ts=[]
        for _ in range(300):
            m=np.zeros_like(bull);m[a0:a1]=np.roll(bull[a0:a1],int(rng.integers(60,a1-a0-60)),0);ts.append(test(x,m,h,win)[3])
        print('h',h,'sd of t with no link: %.2f (a sound test gives 1.00)'%np.std(ts))
    print('seconds %.0f'%(time.time()-t0))

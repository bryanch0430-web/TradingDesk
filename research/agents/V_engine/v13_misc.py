"""Holdout lock, published numbers, fixed-dollar accounting, alert boundary, reused-ticker files, cent test with B2's definition."""
from env import *
import ast,json,re,datetime as dt,pickle,rounds,strategies as s
src=(W/'research/experiments/engine.py').read_text(encoding='utf8');fn=[n for n in ast.parse(src).body if isinstance(n,ast.FunctionDef) and n.name=='seg']
log=OUT/'fake_log.jsonl';log.unlink(missing_ok=True)
for opt in(0,1):
    ns=dict(D=np.array(['2020-12-31','2021-01-04']),SEG=e.SEG,HOLDLOG=log,json=json,dt=dt,np=np,T=2);exec(compile(ast.Module(fn,[]),'x','exec',optimize=opt),ns)
    for a in(None,'x','x'):
        try:print('optimize',opt,'unlock',a,'-> days',int(ns['seg']('HOLD',unlock=a).sum()))
        except AssertionError as x:print('optimize',opt,'unlock',a,'-> refused:',x)
ref={}
for i in(1,2,3):
    for x in json.load(open(W/f'research/results/round{i}.json',encoding='utf8')):
        if x[3:6]==['fixed',1,0]:ref.setdefault((x[0],x[6]),x[7])
ok=bad=0
for l in (W/'research/FAILED_EXPERIMENTS.md').read_text(encoding='utf8').splitlines():
    c=l.replace('*','').split('|');k=c[1].split()[0] if len(c)>4 and c[1].strip() else ''
    if (k,'DISC') in ref:
        for g,txt in(('DISC',c[2]),('VAL',c[3])):
            a,t=[float(q) for q in re.findall(r'[-+]?\d+\.\d+',txt)[:2]];z=ref[k,g];good=round(z['alpha'],1)==a and round(z['t'],1)==t or abs(z['alpha']-a)<.0501 and abs(z['t']-t)<.0501;ok+=good;bad+=not good
            if not good:print('  differs',k,g,a,t,'stored %.3f %.3f'%(z['alpha'],z['t']))
print('FAILED_EXPERIMENTS pairs agree',ok,'differ',bad)
def run(P,Wt,cap,mode):
    O,C,DV=P['O'],P['C'],P['DV'];T,N=O.shape;hs=np.array([e.half(x) for x in P['syms']]);h=np.zeros(N);cash=float(cap);eq=np.full(T,float(cap));on,idr=np.nan_to_num(P['on']),np.nan_to_num(P['id'])
    for t in range(1,T):
        h=h*(1+on[t]);w=Wt[t-1]
        if not np.isnan(w).all():
            E=cash+h.sum();B=E if mode=='compound' else cap;tg=np.where(np.isnan(O[t]),0,np.nan_to_num(w))*B;d=tg-h;d[(np.abs(d)<.05*B)&(tg>0)&(h>0)]=0;d[np.abs(d)<1e-7]=0
            cash-=d.sum()+(np.minimum(1.,.01*np.abs(d))+hs*np.abs(d)).sum();h=h+d
        h=h*(1+idr[t]);eq[t]=cash+h.sum()
    return np.r_[0,eq[1:]/eq[:-1]-1] if mode=='compound' else np.r_[0,np.diff(eq)/cap]
dt_=[];res={}
for k,v in {**s.R1,**s.R2,**s.R3}.items():
    P,Wt,sl,lev=v[1](*v[2][0])
    if lev is not None:continue
    st=rounds.first(Wt);cap=1280.*sl;a=e.sim(P,Wt,cap)['net'];b=run(P,Wt,cap,'fixed');c=run(P,Wt,cap,'compound')
    for g in('DISC','VAL'):
        m=e.seg(g,st);f=lambda x:e.alpha(x[m]-e.RF[m],e.SPY[m]-e.RF[m])[1];dt_.append((abs(f(b)-f(a)),k,g));res[k,g]=(f(a),f(c))
print('|t| change, fixed-dollar account vs engine: median %.2f max %.2f (%s %s)'%(np.median([x[0] for x in dt_]),*max(dt_)));print('real compounding with dollar commissions, E06:',{g:tuple(round(x,2) for x in res['E06',g]) for g in('DISC','VAL')})
rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'));us={u[1] for u in used};late=[]
for f in (W/'data/research/sp/raw').glob('*.json'):
    if f.stem in us:continue
    a=json.loads(f.read_text())['chart']['result'][0];first=dt.datetime.fromtimestamp(a['timestamp'][0],dt.timezone.utc).date().isoformat();sp=[(r[2],r[3]) for r in rows if r[0]==f.stem];late.append((f.stem,first,sp,all(b and b<=first for _,b in sp)))
print('files used by no member span',len(late),'| first bar after every span of that ticker',sum(x[3] for x in late),'| others',[(x[0],x[1]) for x in late if not x[3]])
z=np.load(OUT/'panel.npz');A,M=z['A'],z['M'];C=A[...,3];k=M[-1];Dn=e.D>='2020-12-01';x=C[Dn][:,k]*100
for tol in(.02,.05,.5e-1,.1):print('members on 2020-12-31 with any December 2020 close off the cent grid by more than',tol,'cents:',int((np.abs(x-np.round(x))>tol).any(0).sum()),'of',int(k.sum()))

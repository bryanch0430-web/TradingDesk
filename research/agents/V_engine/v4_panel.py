"""Own rebuild of the member panel from the development files (same selection rule as stocks.py lines 9-36, own reader). Saves panel.npz in V_engine data."""
from env import *
import csv,json,datetime as dt,pickle,stocks
from collections import defaultdict
SP=W/'data/research/sp';D=e.D;T=e.T;IX=e.IX
rows=[r for r in list(csv.reader(open(SP/'intervals.csv',encoding='utf8')))[1:] if not r[3] or r[3]>='2000-01-01']
F={}
def px(s):
    if s not in F:
        o={};f=SP/f'raw/{s}.json'
        if f.exists():
            r=json.loads(f.read_text())['chart']['result'][0];assert max(r['timestamp'])<1609459200
            g=r['meta']['gmtoffset'] or -18000;q=r['indicators']['quote'][0];day=lambda t:(dt.datetime(1970,1,1)+dt.timedelta(seconds=t+g)).strftime('%Y-%m-%d')
            dv=defaultdict(float);[dv.__setitem__(day(v['date']),dv[day(v['date'])]+v['amount']) for v in r['events'].get('dividends',{}).values()]
            for i,t in enumerate(r['timestamp']):
                b=[q[k][i] for k in('open','high','low','close')];d=day(t)
                if all(x is not None and x>0 for x in b) and d in IX:o[IX[d]]=b+[q['volume'][i] or 0,dv.get(d,0.)]
        F[s]=o
    return F[s]
start=defaultdict(list);[start[r[2]].append(r) for r in rows]
nxt={}
for r in rows:
    if r[3]:
        c=[y for y in start[r[3]] if y[0]!=r[0] and y[1].split()[0].lower()==r[1].split()[0].lower()]
        if c:nxt[r[0],r[3]]=c[0]
mem=defaultdict(lambda:np.zeros(T,bool));cov=np.zeros(T);tot=np.zeros(T);used=[];lost=[]
for r in rows:
    m=(D>=max(r[2],'2000-01-01'))&(D<(r[3] or '9'));tot+=m;idx=np.nonzero(m)[0]
    if not len(idx):continue
    ch=[r[0]];c=r
    while (c[0],c[3]) in nxt and len(ch)<6:c=nxt[c[0],c[3]];ch.append(c[0])
    ch.append(stocks.MAN.get(ch[-1],ch[-1]));score=[sum(i in px(s) for i in idx) for s in ch];b=max(reversed(range(len(ch))),key=lambda i:score[i]);s=ch[b]
    h=np.array([i in px(s) for i in idx])
    if h.any() and s not in stocks.REUSED and (r[0],r[3]) not in stocks.REUSED_IV:
        q=np.zeros(T,bool);q[idx[h]]=True;mem[s]|=q;cov+=q;used.append((r,s,ch,int(h.sum()),len(idx)))
    else:lost.append((r,ch,len(idx),s))
S=sorted(mem);A=np.full((T,len(S),6),np.nan)
for j,s in enumerate(S):
    for i,b in F[s].items():A[i,j]=b
np.savez(OUT/'panel.npz',A=A,M=np.stack([mem[s] for s in S],1),S=S,cov=cov,tot=tot);pickle.dump((rows,used,lost,nxt),open(OUT/'rows.pkl','wb'))
print('symbols',len(S),'spans used',len(used),'spans lost',len(lost))
for y in range(2000,2021):
    m=e.YEARFRAC==y;print(y,f"{100*cov[m].sum()/tot[m].sum():.1f}",end='  ')
print()
z=np.load(W/'data/research/agents/B1_engine/panel.npz');print('B1 panel (original build code): same symbols',list(z['S'])==S,'| same membership',z['M'].shape==np.stack([mem[s] for s in S],1).shape and bool((z['M']==np.stack([mem[s] for s in S],1)).all()),'| prices since 2000 equal',bool(np.allclose(np.nan_to_num(z['A'][IX['2000-01-03']:]),np.nan_to_num(A[IX['2000-01-03']:]))))

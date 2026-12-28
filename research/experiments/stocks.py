import os,sys
if os.environ.get('ALLOW_STOCK_DATA_AFTER_2020')!='lead-authorised-holdout':sys.exit('BLOCKED 2026-12-28: this script exposes single-stock prices after 2020-12-31 (closed holdout). See research/reports/pead/02_engine_audit.md')
import csv,json,sys,warnings,numpy as np,engine as e
from collections import defaultdict
warnings.filterwarnings('ignore')
B=e.ROOT/'data/research/sp';T=e.T
MAN=dict(x.split(':') for x in 'FB:META ANTM:ELV PCLN:BKNG COH:TPR HRS:LHX SYMC:GEN NLOK:GEN LB:BBWI LTD:BBWI UTX:RTX BBT:TFC MHP:SPGI MHFI:SPGI JEC:J DISCA:WBD CTL:LUMN FLT:CPAY ABC:COR RE:EG PKI:RVTY CDAY:DAY SQ:XYZ PEAK:DOC HCP:DOC KORS:CPRI WLTW:WTW TMK:GL MMC:MRSH FBHS:FBIN HCBK:HCBK VIAC:PSKY PARA:PSKY CBS:PSKY'.split())
# tickers whose Yahoo history belongs to a different company than the index member (checked by name and dollar volume, before any strategy ran)
REUSED=set('CPWR PARA SII EP CSR GENZ GIC CCU KG ET NSP SUN'.split());REUSED_IV={('GAP','2000-08-30'),('WEN','2008-09-30')}
def build():
    rows=[r for r in list(csv.reader(open(B/'intervals.csv')))[1:] if not r[3] or r[3]>='2000-01-01'];st=defaultdict(list)
    for x in rows:st[x[2]].append(x)
    nx={}
    for x in rows:
        if x[3]:
            s=[y for y in st[x[3]] if y[0]!=x[0] and y[1].split()[0].lower()==x[1].split()[0].lower()]
            if s:nx[(x[0],x[3])]=s[0]
    raw={}
    def px(s):
        if s not in raw:
            f=B/'raw'/f'{s}.json';o={}
            if f.exists():
                r=json.loads(f.read_text())['chart']['result'][0];g=r['meta'].get('gmtoffset',-18000);q=r['indicators']['quote'][0]
                day=lambda t:(e.dt.datetime(1970,1,1)+e.dt.timedelta(seconds=t+g)).date().isoformat();dv=defaultdict(float)
                for d in r.get('events',{}).get('dividends',{}).values():dv[day(d['date'])]+=d['amount']
                for i,t in enumerate(r['timestamp']):
                    b=[q[k][i] for k in('open','high','low','close','volume')];k=day(t)
                    if None in b[:4] or min(b[:4])<=0 or k not in e.IX:continue
                    o[e.IX[k]]=b[:4]+[b[4] or 0,dv.get(k,0.)]
            raw[s]=o
        return raw[s]
    mem=defaultdict(lambda:np.zeros(T,bool));cov=np.zeros(T);tot=np.zeros(T)
    for x in rows:
        m=(e.D>=max(x[2],'2000-01-01'))&(e.D<(x[3] or '9'));tot+=m;c=x;chain=[x[0]]
        while (c[0],c[3]) in nx and len(chain)<6:c=nx[(c[0],c[3])];chain.append(c[0])
        chain.append(MAN.get(chain[-1],chain[-1]));idx=np.nonzero(m)[0];best=max(reversed(chain),key=lambda s:sum(i in px(s) for i in idx))
        h=np.array([i in px(best) for i in idx],bool);mm=np.zeros(T,bool);mm[idx[h]]=True
        if h.any() and best not in REUSED and (x[0],x[3]) not in REUSED_IV:mem[best]|=mm;cov+=mm
    S=sorted(mem);A=np.full((T,len(S),6),np.nan)
    for j,s in enumerate(S):
        for i,b in raw[s].items():A[i,j]=b
    np.savez_compressed(B/'panel.npz',A=A.astype(np.float64),M=np.stack([mem[s] for s in S],1),S=S,cov=cov,tot=tot)
_c={}
def load():
    if not _c:
        z=np.load(B/'panel.npz');A=z['A'];P=dict(O=A[...,0],H=A[...,1],L=A[...,2],C=A[...,3],V=A[...,4],DV=np.nan_to_num(A[...,5]),syms=list(z['S']))
        pc=np.vstack([np.full((1,A.shape[1]),np.nan),P['C'][:-1]]);d=(1-e.WHT)*P['DV'];P['on']=(P['O']+d)/pc-1;P['id']=P['C']/P['O']-1;P['r']=(P['C']+d)/pc-1
        tr=np.cumprod(1+np.nan_to_num(P['r']),0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr;P['M']=z['M'];P['cov']=z['cov'];P['tot']=z['tot'];_c.update(P)
    return _c
if __name__=='__main__':
    build();P=load();print('股票數',len(P['syms']))
    for y in range(2000,2027):
        m=e.YEARFRAC==y;print(y,f"{100*P['cov'][m].sum()/P['tot'][m].sum():.0f}%",end=' ')
    r=P['r'].copy();r[~P['M']]=np.nan;print();print('member 單日 |回報|>45%:',[(e.DAYS[t],P['syms'][j],round(r[t,j],2)) for t,j in np.argwhere(np.abs(r)>.45)][:60])

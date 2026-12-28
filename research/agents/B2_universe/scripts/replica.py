"""Verbatim copy of the selection logic in stocks.py build(), reading sp/raw read-only and writing to our own folder. Logs one line per interval row."""
import json, csv, sys, numpy as np
from collections import defaultdict
from common import *
MAN=dict(x.split(':') for x in 'FB:META ANTM:ELV PCLN:BKNG COH:TPR HRS:LHX SYMC:GEN NLOK:GEN LB:BBWI LTD:BBWI UTX:RTX BBT:TFC MHP:SPGI MHFI:SPGI JEC:J DISCA:WBD CTL:LUMN FLT:CPAY ABC:COR RE:EG PKI:RVTY CDAY:DAY SQ:XYZ PEAK:DOC HCP:DOC KORS:CPRI WLTW:WTW TMK:GL MMC:MRSH FBHS:FBIN HCBK:HCBK VIAC:PSKY PARA:PSKY CBS:PSKY'.split())
REUSED=set('CPWR PARA SII EP CSR GENZ GIC CCU KG ET NSP SUN'.split());REUSED_IV={('GAP','2000-08-30'),('WEN','2008-09-30')}
rows=[r for r in ROWS if not r[3] or r[3]>='2000-01-01'];st=defaultdict(list)
for x in rows:st[x[2]].append(x)
nx={}
for x in rows:
    if x[3]:
        s=[y for y in st[x[3]] if y[0]!=x[0] and y[1].split()[0].lower()==x[1].split()[0].lower()]
        if s:nx[(x[0],x[3])]=s[0]
raw={}
def px(s):
    if s not in raw:
        f=RAW/f'{s}.json'; raw[s]=bars(read(f))[0] if f.exists() else {}
    return raw[s]
def main():
    mem=defaultdict(lambda:np.zeros(T,bool));cov=np.zeros(T);tot=np.zeros(T);log=[]
    for x in rows:
        if x[2]>='2021-01-01':continue   # outside development; no effect on 2000-2020
        m=(D>=max(x[2],'2000-01-01'))&(D<(x[3] or '9'));tot+=m;c=x;chain=[x[0]]
        while (c[0],c[3]) in nx and len(chain)<6:c=nx[(c[0],c[3])];chain.append(c[0])
        chain.append(MAN.get(chain[-1],chain[-1]));idx=np.nonzero(m)[0];best=max(reversed(chain),key=lambda s:sum(i in px(s) for i in idx))
        h=np.array([i in px(best) for i in idx],bool);mm=np.zeros(T,bool);mm[idx[h]]=True
        used=bool(h.any() and best not in REUSED and (x[0],x[3]) not in REUSED_IV)
        if used:mem[best]|=mm;cov+=mm
        ks=px(best)
        log.append(dict(ticker=x[0],company=x[1],start=x[2],end=x[3],chain='>'.join(dict.fromkeys(chain)),best=best,days=len(idx),bars=int(h.sum()),used=used,first=DAYS[min(ks)] if ks else '',last=DAYS[max(ks)] if ks else ''))
    S=sorted(mem);A=np.full((T,len(S),6),np.nan)
    for j,s in enumerate(S):
        for i,b in raw[s].items():A[i,j]=b
    np.savez_compressed(OUT/'panel.npz',A=A,M=np.stack([mem[s] for s in S],1),S=S,cov=cov,tot=tot)
    json.dump(log,open(OUT/'rows.json','w'),indent=0)
    print('raw files',len(list(RAW.glob('*.json'))),'panel names',len(S),'rows',len(log),'used',sum(l['used'] for l in log))
    M=np.stack([mem[s] for s in S],1)
    for y in range(2000,2021):
        m=YR==y;print(y,'members/day %.1f'%tot[m].mean(),'cov/day %.1f'%cov[m].mean(),'coverage %.1f%%'%(100*cov[m].sum()/tot[m].sum()),'panel M/day %.1f'%M[m].sum(1).mean(),'double count/day %.2f'%(cov[m]-M[m].sum(1)).mean())
if __name__=='__main__':main()

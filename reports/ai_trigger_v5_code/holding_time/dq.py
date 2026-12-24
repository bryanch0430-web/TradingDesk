import json,sys,numpy as np
M=sys.argv[1]
spy=[b[0] for b in json.load(open(M+'/idx/SPY.json'))['bars']]
for d,l in(('lev','UPRO SOXL TECL FAS LABU TNA ERX'),('idx','SPY SMH XLK XLF XBI IBB IWM XLE')):
    for s in l.split():
        b=json.load(open(f'{M}/{d}/{s}.json'))['bars'];k=[x[0] for x in b];a=np.array([x[1:6] for x in b],float)
        o,h,lo,c,v=a.T
        cal=[x for x in spy if k[0]<=x<=k[-1]]
        m=np.array(k)>='2010-01-01'
        r=np.abs(c[1:]/c[:-1]-1);i=int(np.argmax(np.where(m[1:],r,0)))
        w=(h<np.maximum(o,c)*(1-1e-6))|(lo>np.minimum(o,c)*(1+1e-6))
        print(s,len(k),k[0],k[-1],'dup',len(k)-len(set(k)),'sorted',k==sorted(k),'missing',len(set(cal)-set(k)),'extra',len(set(k)-set(cal)),'nonpos/nan',int((~(a[:,:4]>0)).any(1).sum()),'ohlc_bad>=2010',int((w&m).sum()),'v0>=2010',int(((v==0)&m).sum()),'open==prevclose%',round(100*np.mean((np.abs(o[1:]/c[:-1]-1)<1e-7)[m[1:]]),1),'maxmove',k[i+1],round(c[i+1]/c[i]-1,3))

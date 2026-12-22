# Desk daily alert codes on 2009-2026 history, next-open entry. Desk code (kline.analyze) executed from source text with a stub Bar.
import json,sys,types,datetime as dt,collections,statistics as st,pathlib
from decimal import Decimal
from dataclasses import dataclass
from concurrent.futures import ProcessPoolExecutor
S=pathlib.Path(__file__).parent; REPO=pathlib.Path(r"C:/Users/Bryan/Documents/S3-event-research")
@dataclass
class Bar: d:object;o:object;h:object;lo:object;c:object;v:object
m=types.ModuleType('event_desk');dm=types.ModuleType('event_desk.data');dm.Bar=Bar
sys.modules['event_desk']=m;sys.modules['event_desk.data']=dm
K={'__name__':'kl'};exec(compile((REPO/'event_desk/kline.py').read_text(encoding='utf-8'),'kline','exec'),K)
PAIR={'UPRO':('SPX',1),'SPXU':('SPX',-1),'SOXL':('SEMI',1),'SOXS':('SEMI',-1),'TECL':('TECH',1),'TECS':('TECH',-1),'FAS':('FIN',1),'FAZ':('FIN',-1),'LABU':('BIO',1),'LABD':('BIO',-1),'TNA':('RUT',1),'TZA':('RUT',-1),'ERX':('NRG',1),'ERY':('NRG',-1),'GLD':('GOLD',1),'UGL':('GOLD',1),'GLL':('GOLD',-1),'SLV':('SILV',1),'AGQ':('SILV',1),'ZSL':('SILV',-1),'TMF':('TSY',1),'TMV':('TSY',-1)}
SEG={'2009-2019':('design_hist','2000-01-01','2019-12-31'),'2020-2025':('sealed_hist','2020-01-01','2025-10-15'),'2026':('spent_290','2025-10-16','2026-12-31')}
def load(seg,s):
    f=S/'hist'/SEG[seg][0]/SEG[seg][0]/f'{s}.json'
    if not f.exists(): return []
    out=[]
    for b in json.loads(f.read_text())['bars']:
        x=[Decimal(b[i]).quantize(Decimal('0.0001')) for i in range(1,6)]
        out.append(Bar(dt.date.fromisoformat(b[0]),*x))
    return out
def one(a):
    seg,s=a;b=load(seg,s);R=[];bad=0
    lo,hi=SEG[seg][1:]
    for i in range(60,len(b)-1):
        x=b[i]
        if not(x.lo<=min(x.o,x.c) and x.h>=max(x.o,x.c) and x.lo>0): bad+=1
        if not(lo<=x.d.isoformat()<=hi) or b[i+1].d.isoformat()>hi: continue
        n=b[i+1]; r_id=float(n.c/n.o)-1; r_on=float(n.o/x.c)-1; mae=float(n.lo/n.o)-1
        r3=float(b[i+3].c/n.o)-1 if i+3<len(b) else None
        A=[]
        if '--noalerts' not in sys.argv:
            q=K['analyze'](b[max(0,i-289):i+1]); A=[(z['code'],z['bias']) for z in q['alerts']] if q else []
        R.append((seg,s,n.d,r_id,r_on,r3,mae,A))
    return R,bad,len(b),(seg,s)
if __name__=='__main__':
    import pickle
    jobs=[(g,s) for g in SEG for s in PAIR]
    with ProcessPoolExecutor() as ex: res=list(ex.map(one,jobs))
    print('bars',sum(r[2] for r in res),'OHLC violations',sum(r[1] for r in res),[ (r[3],r[1]) for r in res if r[1]][:8])
    pickle.dump([x for r in res for x in r[0]],open(S/'hist.pkl','wb'))

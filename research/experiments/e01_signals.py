"""Step 3: the desk's own daily alerts (event_desk/kline.py, unmodified source) as raw entries, no AI. Buy next open, sell at the close h sessions later."""
import sys,types,pickle,datetime as dt,numpy as np,engine as e
from decimal import Decimal
from dataclasses import dataclass
from concurrent.futures import ProcessPoolExecutor
@dataclass
class Bar:d:object;o:object;h:object;lo:object;c:object;v:object
m=types.ModuleType('event_desk');dm=types.ModuleType('event_desk.data');dm.Bar=Bar;sys.modules['event_desk']=m;sys.modules['event_desk.data']=dm
K={'__name__':'kl'};exec(compile((e.ROOT/'event_desk/kline.py').read_text(encoding='utf-8'),'kline','exec'),K)
LEV="UPRO SPXU SOXL SOXS TECL TECS FAS FAZ LABU TNA TZA ERX ERY GLD SLV TMF TMV".split()
NEW="EWA EWC EWD EWG EWH EWI EWJ EWL EWM EWP EWQ EWS EWT EWU EWW EWY EWZ EZA FXI XLB XLI XLP XLU XLV XLY XRT XHB XME GDX KRE IYT ITA".split()
def one(s):
    b=e.load(s);d=[x for x in sorted(b) if '2001-01-01'<=x<='2020-12-31'];q=Decimal('0.0001')
    B=[Bar(dt.date.fromisoformat(x),*[Decimal(v).quantize(q) for v in b[x][:4]],Decimal(int(b[x][4]))) for x in d];out=[]
    for i in range(60,len(B)):
        a=K['analyze'](B[max(0,i-205):i+1]);out.append((d[i],[(z['code'],z['bias']) for z in a['alerts']] if a else []))
    return s,out
if __name__=='__main__':
    with ProcessPoolExecutor(4) as ex:R=dict(ex.map(one,LEV+NEW,chunksize=1))
    pickle.dump(R,open(e.ROOT/'data/research/e01_alerts.pkl','wb'));print(sum(len(v) for v in R.values()),'bars')

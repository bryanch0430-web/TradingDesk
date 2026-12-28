"""How often does the input have a hole? A hole = the exchange was open (SPY bar exists), the symbol has bars before and after, but no bar that day."""
import sys,json,pathlib,datetime as dt
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'experiments'))
import engine as e,numpy as np
print('DAYS',e.DAYS[0],e.DAYS[-1],e.T); assert e.DAYS[-1]<'2021-01-01'
def scan(folder,files):
    nh=0;nd=0;amt=[];rows=[];cnt=0
    for f in files:
        s=f.stem
        if s.startswith('_'):continue
        r=json.loads(f.read_text())['chart']['result'][0];g=r['meta'].get('gmtoffset') or -18000;q=r['indicators']['quote'][0]
        day=lambda t:(dt.datetime(1970,1,1)+dt.timedelta(seconds=t+g)).date().isoformat()
        have={}
        for i,t in enumerate(r['timestamp']):
            b=[q[k][i] for k in('open','high','low','close')]
            if None in b or b[3]<=0 or b[0]<=0:continue
            have[day(t)]=b
        if not have:continue
        cnt+=1;ds=sorted(have);assert ds[-1]<'2021-01-01'
        inside=[d for d in e.DAYS if ds[0]<=d<=ds[-1]];miss=[d for d in inside if d not in have];nh+=len(miss)
        dv=r.get('events',{}).get('dividends',{}).values();lost=[(day(x['date']),x['amount']) for x in dv if day(x['date']) not in have and ds[0]<=day(x['date'])<=ds[-1]];nd+=len(lost)
        off=[d for d in ds if d>='1993-02-01' and d not in e.IX]
        if miss or lost or off:rows.append((s,ds[0],ds[-1],len(ds),'holes',len(miss),miss[:3],'lost divs',lost[:3],'off-calendar',len(off)))
    return cnt,nh,nd,rows
for lab,p in(('funds',e.RAW),('stocks (dev, download in progress)',e.ROOT/'data/research/sp/raw')):
    fs=sorted(p.glob('*.json'));c,nh,nd,rows=scan(p,fs);print(lab,'files',c,'holes',nh,'dividends on a day without a bar',nd,'symbols affected',len(rows))
    for x in rows[:25]:print('  ',x)

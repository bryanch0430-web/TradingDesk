"""Are the PEAD price files split-adjusted, including splits after 2020? Development files only (cut at 2020-12-31).
Test: real closes are whole cents. A later split leaves closes that are not whole cents after the last split listed in the file.
Prints counts, no names of affected stocks except AAPL/AMZN before 2021."""
import json,pathlib,sys,datetime as dt
import numpy as np
raw=pathlib.Path(sys.argv[1]);day=lambda t:(dt.datetime(1970,1,1)+dt.timedelta(seconds=t-18000)).date().isoformat()
def load(s):
    r=json.loads((raw/f'{s}.json').read_text())['chart']['result'][0];return r
r=load('AAPL');ts=[day(t) for t in r['timestamp']];c=r['indicators']['quote'][0]['close']
print('last date',ts[-1]);print('AAPL file close 2014-06-06:',c[ts.index('2014-06-06')],' splits listed:',[(day(v['date']),v.get('splitRatio')) for v in r['events'].get('splits',{}).values()])
n=ok=0;hidden=0;gt=0;age=[]
for f in sorted(raw.glob('*.json')):
    r=json.loads(f.read_text())['chart']['result'][0];t=r['timestamp']
    if day(t[-1])<'2020-12-01':continue            # only stocks still trading at the end of 2020
    sp=[v['date'] for v in r['events'].get('splits',{}).values()];last=max(sp) if sp else 0
    c=np.array([x for x,u in zip(r['indicators']['quote'][0]['close'],t) if u>last+86400*2 and x and day(u)>='2015-01-01'][-250:])
    if len(c)<100:continue
    n+=1;e=np.abs(c*100-np.round(c*100))           # distance from a whole cent
    if (e<.02).mean()>.97:ok+=1
    else:hidden+=1
print('stocks alive in Dec 2020:',n,'| closes are whole cents after the last listed split:',ok,'| not whole cents (a later adjustment is hidden in the price):',hidden,f'= {hidden/n:.0%}')

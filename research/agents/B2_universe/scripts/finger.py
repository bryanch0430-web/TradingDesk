"""Fingerprint a price file: first/last bar, split events and dividend sizes, median dollar volume per year. usage: finger.py SYM ..."""
import sys
from common import *
import replica as R
for s in sys.argv[1:]:
    f=RAW/f'{s}.json'
    if not f.exists(): print(s,'NO FILE',MISS.get(s,'not fetched')); continue
    r=read(f); g=r['meta']['gmtoffset']; k=R.px(s); i=sorted(k); names=[(x[1],x[2],x[3]) for x in ROWS if x[0]==s]
    print('==',s,r['meta']['instrumentType'],r['meta']['exchangeName'],'bars',DAYS[i[0]],DAYS[i[-1]],'first ever',day(r['timestamp'][0],g),'rows',names)
    print('  splits',[(day(v['date'],g),v['splitRatio']) for v in sorted(r['events'].get('splits',{}).values(),key=lambda v:v['date']) if day(v['date'],g)>='1998'])
    d=defaultdict(list)
    for v in r['events'].get('dividends',{}).values(): d[day(v['date'],g)[:4]].append(round(v['amount'],4))
    print('  div',{y:sorted(v) for y,v in sorted(d.items()) if y>='2000'})
    print('  med $M vol',{y:round(float(np.median([k[t][3]*k[t][4] for t in i if YR[t]==y]))/1e6,1) for y in range(2000,2021) if any(YR[t]==y for t in i)})

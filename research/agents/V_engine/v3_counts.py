"""Trial counts, stress tests, claims, dates of files. Never reads tr/win of round 4 validation rows."""
from env import *
import json,csv,collections,math,re
from statistics import NormalDist
L=lambda i:json.load(open(W/f'research/results/{i}.json',encoding='utf8'))
port=0;sr=[]
for i in(1,2,3):
    q=L(f'round{i}');a={(x[0],tuple(x[2])) for x in q};b={(x[0],tuple(x[2]),x[3],x[4],x[5]) for x in q};port+=len(a);print('round',i,'settings',len(a),'incl. cost/fee/delay',len(b),'rows',len(q))
    sr+=[(i,x[7]['sharpe']) for x in q if x[6]=='DISC' and x[3]=='fixed' and x[4]==1 and x[5]==0]
q=L('round4');nost={(x[0],tuple(x[2]),x[3]) for x in q if not x[4]};allr={(x[0],tuple(x[2]),x[3],json.dumps(x[4])) for x in q}
print('round 4 settings without stress',len(nost),'with stress',len(allr),'rows',len(q),'validation rows',sum(x[5]=='VAL' for x in q))
print('S01: counted among the 55:',sorted(k for k in nost if k[0]=='S01'),len([k for k in nost if k[0]=='S01']),'| with cost 2x and delay:',len([k for k in allr if k[0]=='S01']))
z=L('e01');c={(x[0],x[2],x[3]) for x in z};print('E01 cells',len(c),'without BULL/BEAR',len({k for k in c if k[1] not in('BULL','BEAR')}),'| portfolios R1-3',port,'| sum',57+220+port+len(nost))
r=list(csv.DictReader(open(W/'research/experiment_registry.csv',encoding='utf8')));print('registry rows',len(r))
h=L('holdout_F01_F02');print('holdout lines',len(h));src=(W/'research/experiments/holdout.py').read_text(encoding='utf8');import strategies as s;print('funds run on 2021-2026 by holdout.py line 28:',s.MA10,'MA8 subset',set(s.MA8)<=set(s.MA10),'| line 21 uses SPY, IEF')
ND=NormalDist();g=.5772
def E0(sd,N):return sd*((1-g)*ND.inv_cdf(1-1/N)+g*ND.inv_cdf(1-1/(N*math.e)))
x=np.array([v for i,v in sr if i<3]);y=np.array([v for i,v in sr]);print('luck benchmark: N=338 sd %.3f -> %.2f | N=405 sd %.3f -> %.2f | N=439 -> %.2f'%(x.std(),E0(x.std(),338),y.std(),E0(y.std(),405),E0(y.std(),439)))
print('round 4 k=1 S01 and side settings passing Discovery on both:',[(x[0],x[2],x[3]) for x in q if x[5]=='DISC' and not x[4] and x[6]['t']>=2 and x[6]['ewt']>=2])
val={(x[0],tuple(x[2]),x[3]):x[6] for x in q if x[5]=='VAL' and not x[4]};print('... their Validation t:',[(k,round(val[k]['t'],2),round(val[k]['ewt'],2)) for k in [(x[0],tuple(x[2]),x[3]) for x in q if x[5]=='DISC' and not x[4] and x[6]['t']>=2 and x[6]['ewt']>=2]])
print('gross passes on both gates:',[k for k in val if val[k]['gt']>=1 and val[k]['ewgt']>=1 and any(x[0]==k[0] and tuple(x[2])==k[1] and x[3]==k[2] and x[5]=='DISC' and not x[4] and x[6]['gt']>=2 and x[6]['ewgt']>=2 for x in q)])
print('max share k/n over validation rows: %.1f%%'%max(100*min(x[3],x[6]['ntr'])/x[6]['ntr'] for x in q if x[5]=='VAL' and x[6]['ntr']))
# SPY profit factor
b=dict(net=e.SPY,gross=e.SPY,turn=e.SPY*0,trades=[],exp=e.SPY*0+1)
print('SPY monthly profit factor',{g:round(e.stats(b,e.seg(g))['pf'],2) for g in('DISC','VAL')},'holdout (stored)',round(h['SPY']['pf'],2))
# file dates
CUT=1609459200
for lab,p in(('funds','macro'),('stocks','sp')):
    n=0;late=0;ends=collections.Counter();lastvalid=collections.Counter();keys=collections.Counter()
    for f in (W/f'data/research/{p}/raw').glob('*.json'):
        a=json.loads(f.read_text())['chart']['result'][0];n+=1;ts=a['timestamp'];late+=max(ts)>=CUT;late+=any(v['date']>=CUT for ev in a['events'].values() for v in ev.values());keys.update(a['meta'].keys())
        q_=a['indicators']['quote'][0];k=[t for i,t in enumerate(ts) if all(q_[c][i] is not None for c in('open','high','low','close'))]
        ends[e.dt.datetime.fromtimestamp(max(ts),e.dt.timezone.utc).date().isoformat()]+=1;lastvalid[e.dt.datetime.fromtimestamp(max(k),e.dt.timezone.utc).date().isoformat()]+=1
    print(lab,'files',n,'with anything on or after 2021-01-01:',late,'| last bar',dict(ends),'| last VALID bar',dict(lastvalid),'| meta keys',sorted(keys))
print('any other file of prices in this worktree data/:',[str(p.relative_to(W)) for p in (W/'data').rglob('*') if p.is_file() and p.suffix in('.csv','.parquet','.npz','.pkl','.zip','.db') and 'V_' not in str(p) and not any(q in str(p) for q in('A1_','A2_','A3_','C1_','C2_','C3_','D1_','D2_','K_'))][:40])

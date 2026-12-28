"""Rename links only (reason = rename): which on-disk targets have bars inside the lost span, and does the SEC name at that time agree? Then compare with B2's list of 31."""
from env import *
import csv,re,json,pickle,ast
src=(W/'research/agents/V_engine/v5_identity.py').read_text(encoding='utf8').split('bad=[]')[0];exec(src.split('from env import *')[1])
L=list(csv.DictReader(open(W/'data/research/agents/B2_universe/ext/sp500_changes.csv',encoding='utf8')));ren={(r['ticker'],r['date']):r['related'] for r in L if r['action']=='remove' and r['reason']=='rename' and r['related']}
import stocks,collections,datetime as dt
st=collections.defaultdict(list);[st[r[0]].append(r) for r in rows];cache={}
def days(s):
    if s not in cache:
        f=W/f'data/research/sp/raw/{s}.json';cache[s]=set()
        if f.exists():
            a=json.loads(f.read_text())['chart']['result'][0];g=a['meta']['gmtoffset'] or -18000;cache[s]={(dt.datetime(1970,1,1)+dt.timedelta(seconds=x+g)).strftime('%Y-%m-%d') for x,c in zip(a['timestamp'],a['indicators']['quote'][0]['close']) if c}
    return cache[s]
out=[]
for r,ch,n,s in lost:
    t,z=r[0],r[3];path=[t]
    while (t,z) in ren and len(path)<9:
        t=ren[t,z];path.append(t);nx=[x for x in st[t] if x[2]==z]
        if not nx:break
        z=nx[0][3]
    if len(path)==1 or t not in {f.stem for f in (W/'data/research/sp/raw').glob('*.json')}:continue
    d=[x for x in e.DAYS if max(r[2],'2000-01-01')<=x<(r[3] or '9')];k=len(days(t)&set(d))
    if not k:continue
    c=by.get(t,[None])[0];nm=[]
    if c:
        fn=json.loads(c['formerNames'] or '[]');nm=[f['name'] for f in fn if (f['to'] or '9')[:10]>=d[0] and (f['from'] or '0')[:10]<=d[-1]]
        if max([(f['to'] or '')[:10] for f in fn] or [''])<d[-1]:nm.append(c['name'])
    out.append((r[0],r[1],r[2],r[3],t,k,sorted(set(nm)),any(sim(r[1],x) for x in nm)))
b2=re.search(r'on disk but not linked: (\[.*\])',(W/'research/agents/B2_universe/out/surv.txt').read_text(encoding='utf8'));b2=ast.literal_eval(b2.group(1));B={(x[0],x[1]) for x in b2};print('B2 list',len(b2),'days',sum(x[4] for x in b2))
print('rename links with bars in the lost span:',len(out));print('not in B2 list:');[print('  ',o) for o in out if (o[0],o[2]) not in B]
print('in B2 list but the SEC name at the time differs (needs a look):');[print('  ',o) for o in out if (o[0],o[2]) in B and not o[7]]
print('B2 list entries not produced by rename links:',[x for x in b2 if (x[0],x[1]) not in {(o[0],o[2]) for o in out}])
for r in L:
    if r['ticker'] in('WLTW','WTW','DISCA','WBD','HFC','DINO') and r['date']>'2021':print(r['date'],r['action'],r['ticker'],r['company'],r['reason'],r['related'],r['note'][:160])
def dv(s,y):
    a=json.loads((W/f'data/research/sp/raw/{s}.json').read_text())['chart']['result'][0];return [round(v['amount'],4) for v in a['events'].get('dividends',{}).values() if dt.datetime.fromtimestamp(v['date'],dt.timezone.utc).year==y]
print('LIN file dividends 2017 (Praxair paid 0.7875 a quarter):',dv('LIN',2017),'first bar',min(days('LIN')));print('VTRS first bar',min(days('VTRS')),'dividends 2015',dv('VTRS',2015))

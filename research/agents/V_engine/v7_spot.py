"""Spot facts from single files (all before 2021) and from the SEC company list."""
from env import *
import json,re,pickle,datetime as dt,pyarrow.parquet as pq,pyarrow.compute as pc
rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'))
z=np.load(OUT/'panel.npz');A,S=z['A'],list(z['S']);col=lambda s:A[:,S.index(s)]
def raw(s):return json.loads((W/f'data/research/sp/raw/{s}.json').read_text())['chart']['result'][0]
def ev(s,k):return [(dt.datetime.fromtimestamp(v['date'],dt.timezone.utc).date().isoformat(),v.get('amount',v.get('splitRatio'))) for v in sorted(raw(s)['events'].get(k,{}).values(),key=lambda v:v['date'])]
def mv(s,d):i=e.IX[d];x=col(s);return round(100*(x[i,3]/x[i-1,3]-1),1)
print('MRK 2004-09-30 (Vioxx withdrawal; Merck fell, Schering-Plough did not):',mv('MRK','2004-09-30'),'%  splits',ev('MRK','splits'))
t=pq.read_table(W/'data/research/sec/companies.parquet').to_pylist()
for q in('USB','JPM','MRK','T','CB','WM','PLD','GOOGL','DIS','CNC','MNST','IR','JCI','DD'):
    for c in t:
        if q in re.split(r'[,\s|;\[\]\'"]+',c['tickers'] or ''):print(q,c['cik'],c['name'],'<-',[(f['name'],(f['from'] or '')[:10],(f['to'] or '')[:10]) for f in json.loads(c['formerNames'] or '[]')])
print('Firstar record:',[(c['cik'],c['name'],c['formerNames']) for c in t if 'FIRSTAR' in (c['name']+c['formerNames']).upper()][:4])
print('USB splits',ev('USB','splits'),'dividends 2000',[x for x in ev('USB','dividends') if x[0][:4] in('1999','2000','2001')])
print('JPM splits',ev('JPM','splits'))
print('rows for ACE/TYC/IR/MNST/CB/JCI/PLD/AMB:');[print('  ',r) for r in rows if r[0] in('ACE','TYC','IR','MNST','MWW','TMPW','CB','JCI','PLD','AMB','GDI','CNC','BIIB','BGEN','TT','ASD','FTR','IDPH')]
i0,i1=e.IX['2003-05-01'],e.IX['2008-11-07'];x=col('MNST');print('MNST close ratio over the Monster Worldwide span x%.1f; median dollar volume 2003 %.3f M'%(x[i1,3]/x[i0,3],np.nanmedian((x[:,3]*x[:,4])[e.YEARFRAC==2003])/1e6))
for s in('PLD','CB','IR','CNC'):print(s,'first bar',dt.datetime.fromtimestamp(raw(s)['timestamp'][0],dt.timezone.utc).date())
print('BMS span on file AMCR:',[(u[0][:4],u[1],u[3],u[4]) for u in used if u[1]=='AMCR'],'| lost:',[(l[0],l[1]) for l in lost if l[0][0] in('BMS','ARNC','AA','PX','MYL','HWM')])
a=raw('AMCR');q=a['indicators']['quote'][0];k=[(dt.datetime.fromtimestamp(tt,dt.timezone.utc).date().isoformat(),q['volume'][i],q['close'][i]) for i,tt in enumerate(a['timestamp'])];print('AMCR file: first bar',k[0],'| zero-volume bars',sum(not v for _,v,_ in k),'last zero-volume',[d for d,v,_ in k if not v][-1],'| sample around 2019-06-11',[y for y in k if '2019-06-05'<=y[0]<='2019-06-14'])

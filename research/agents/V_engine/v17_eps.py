"""Do reported EPS figures (as filed) and the price files use the same share count? No earnings-rule result is computed; only levels are compared."""
from env import *
import json,re,datetime as dt,pyarrow.parquet as pq,pyarrow.compute as pc
t=pq.read_table(W/'data/research/sec/facts.parquet',filters=[('cik','in',[1018724,320193,1045810,310158,64978,14272])]).to_pandas();print('latest filing date in facts',pc.max(pq.read_table(W/'data/research/sec/facts.parquet',columns=['filed'])['filed']).as_py(),'tags',t.tag.unique()[:8])
for nm,c in(('AMZN',1018724),('AAPL',320193),('NVDA',1045810)):
    f=W/f'data/research/sp/raw/{nm}.json'
    if not f.exists():print(nm,'no file');continue
    a=json.loads(f.read_text())['chart']['result'][0];P={(dt.datetime.fromtimestamp(x,dt.timezone.utc).date().isoformat()):v for x,v in zip(a['timestamp'],a['indicators']['quote'][0]['close'])}
    q=t[(t.cik==c)&(t.tag=='epsd')&t.form.isin(['10-K'])];q=q[(q.end>='2010')&((pd:=__import__('pandas')).to_datetime(q.end)-pd.to_datetime(q.start)).dt.days.between(350,380)].sort_values(['end','filed']).drop_duplicates('end')
    print(nm,[(r.end,'first filed '+r.filed,'EPS',r.val,'file price',round(P[max(d for d in P if d<=r.filed)],2),'P/E %.1f'%(P[max(d for d in P if d<=r.filed)]/r.val)) for r in q.itertuples()][-7:])
f=pq.read_table(W/'data/research/sec/filings.parquet',filters=[('cik','in',[310158,64978,14272])]).to_pandas();
for c in(310158,64978,14272):
    x=f[(f.cik==c)&f.form.isin(['10-Q','10-K','8-K'])];print('CIK',c,'filings',len(x),x.filingDate.min() if len(x) else '',x.filingDate.max() if len(x) else '','| items 2.02:',int(x['items'].str.contains('2.02').sum()) if len(x) else 0)
co=pq.read_table(W/'data/research/sec/companies.parquet',columns=['cik','name','tickers']).to_pandas()
print(co[co.cik.isin([310158,64978,34088,96021,6769])].to_string());print(co[co.name.str.contains('EXXON MOBIL|SYSCO CORP|^APACHE CORP|^APA CORP|BLACKROCK, INC|BlackRock, Inc|ExxonMobil',regex=True)].to_string())
j=json.load(open(W/'data/research/sec/company_tickers_exchange.json'));print([r for r in j['data'] if r[2] in('XOM','SYY','APA','BLK','NAVI','MRK','CB')])

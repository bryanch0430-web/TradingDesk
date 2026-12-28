"""A1-01: 2022/2023 copies of SEC JSON (Tesla, Apple) against header times (ZipLime), Item 2.02 8-Ks."""
import sys, json, pandas as pd
A1,O=sys.argv[1:3]; Z=pd.read_parquet(O+'/zip_announcements.parquet'); T={(int(c),a):u for c,a,u in zip(Z.cik,Z.accession_number,pd.to_datetime(Z.announced_at,utc=True))}
for f,c in(('sub_fixture.json',1318605),('aapl.json',320193),('aapl001.json',320193)):
    d=json.load(open(f'{A1}/{f}',encoding='utf8')); r=d['filings']['recent'] if 'filings' in d else d; L=[]
    for a,x in zip(r['accessionNumber'],r['acceptanceDateTime']):
        if (c,a) in T: L.append(round((pd.Timestamp(x[:19],tz='UTC')-T[(c,a)]).total_seconds()/3600,2))
    print(f,'n',len(L),pd.Series(L).value_counts().to_dict())

"""End-to-end join nobody measured: Item 2.02 event -> company with an exchange-listed common stock on that day (Sharadar master by CIK) -> symbol in the HF minute set.
Split by whether the stock was still trading at 2020-12-31. Metadata only, no prices."""
import sys, re, pandas as pd, numpy as np
S,O,A3=sys.argv[1:4]
F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet').set_index('cik')
T=[c for c in (1068124,1068125,1068126)]; dummies=C[C.index.isin(F[(F.reportDate<'2002')&(F.filingDate>'2015')&F.form.str.startswith('8-K')].cik.unique())]; print(dummies[['name']].to_string())
E=F[(F.form=='8-K')&F['items'].str.contains('2.02',regex=False)&(F.filingDate>='2004-08-23')].copy(); E['d']=pd.to_datetime(E.filingDate).astype('datetime64[ns]')
Z=pd.read_parquet(O+'/zip_announcements.parquet',columns=['cik','accession_number','ticker','ticker_confidence']); Z['cik']=Z.cik.astype(int)
E=E.merge(Z.rename(columns={'accession_number':'accessionNumber'}),on=['cik','accessionNumber'],how='inner'); print('events',len(E))
m=pd.read_csv(A3+'/vendor/shar_tickers_stocks.csv',dtype=str,keep_default_na=False); m['cik']=pd.to_numeric(m.secfilings.str.extract(r'CIK=0*(\d+)')[0]); 
for c in('firstpricedate','lastpricedate'): m[c]=pd.to_datetime(m[c]).astype('datetime64[ns]')
print('master',len(m),'cik present %.4f'%m.cik.notna().mean(),'delisted',(m.isdelisted=='Y').sum())
com=m[m.category.str.contains('Common Stock')&m.cik.notna()].copy(); com['cik']=com.cik.astype(int); com['base']=com.ticker.str.replace(r'\d+$','',regex=True)
ex=com.exchange; print('exchange of common',ex.value_counts().to_dict())
j=E[['cik','accessionNumber','d']].merge(com[['cik','base','permaticker','exchange','firstpricedate','lastpricedate','category']],on='cik'); j=j[(j.firstpricedate<=j.d)&(j.lastpricedate>=j.d-pd.Timedelta(days=5))]
j=j.sort_values('category').drop_duplicates(['cik','accessionNumber'],keep='last'); E=E.merge(j.drop(columns='d'),on=['cik','accessionNumber'],how='left'); E['priced']=E.permaticker.notna(); E['y']=E.d.dt.year
g=E.groupby('y').agg(events=('priced','size'),with_priced_common=('priced','mean')); print((g.assign(with_priced_common=(100*g.with_priced_common).round(1))).T.to_string())
P=E[E.priced].copy(); P['dead']=P.lastpricedate<'2020-12-28'
hf={}
import pathlib
for f in pathlib.Path(A3+'/hf_ticks').glob('tick_*.csv'):
    hf[f.stem[5:]]=set(pd.read_csv(f,keep_default_na=False).ticker)
nq=lambda s:s if len(s)!=5 else s[:4]+'.'+s[4]
# nearest June list within the same year; restrict to events in Apr-Aug so the June list is close, and to stocks still trading at end June
rows=[]
P['zt']=P.ticker.fillna('').str.replace('-','.',regex=False); P['sb']=P.base.str.replace('-','.',regex=False)
for y in range(2005,2021):
    h=hf[f'{y}-06']; h2=h|{x.replace('.','') for x in h}
    q=P[(P.y==y)&P.d.dt.month.between(4,8)&(P.lastpricedate>=f'{y}-06-10')&(P.firstpricedate<=f'{y}-06-20')].drop_duplicates('cik')
    zi=q.zt.map(lambda s:s in h2 or s.replace('.','') in h2); si=q.sb.map(lambda s:s in h2 or s.replace('.','') in h2)
    for lab,k in(('dead by 2020',q.dead),('alive',~q.dead)):
        rows.append((y,lab,int(k.sum()),round(100*(q[k].zt!='').mean(),1),round(100*zi[k].mean(),1),round(100*si[k].mean(),1),round(100*(zi|si)[k].mean(),1)))
R=pd.DataFrame(rows,columns=['year','grp','companies','ZipLime has ticker%','ZipLime ticker in HF%','Sharadar last ticker in HF%','either%']); print(R.pivot(index='year',columns='grp').to_string())
print('ZipLime ticker equals Sharadar last ticker: dead %.3f alive %.3f'%tuple((P[P.dead==b].zt.str.replace('.','')==P[P.dead==b].sb.str.replace('.','')).mean() for b in(True,False)))
P.drop(columns=['primaryDocument']).to_parquet(O+'/events_joined.parquet')

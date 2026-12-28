"""A1-13/A1-06/A2-3: (a) mirror press-release EPS vs first-filed XBRL EPS (same quarter, <=2011); (b) Item 2.02 coverage by revenue from ZipLime+facts; (c) ZipLime EPS lag."""
import sys, pandas as pd, numpy as np
A1,O,S=sys.argv[1:4]
P=pd.read_csv(A1+'/sample_press_release_2004_2011.csv',keep_default_na=False,dtype=str); print(list(P.columns)); P['cik']=P.cik.astype(int); P['d']=pd.to_datetime(P.date); 
for c in('eps','eps_prev'): P[c]=pd.to_numeric(P[c],errors='coerce')
y=P.d.dt.year; print('EPS and prior both found by year',(P.assign(b=P.eps.notna()&P.eps_prev.notna()).groupby(y).b.mean()*100).round(0).to_dict())
f=pd.read_parquet(S+'/facts.parquet',columns=['cik','tag','start','end','val','form','filed']); f=f[f.tag.isin(['epsd','epsb'])]; f['e']=pd.to_datetime(f.end); f['n']=(f.e-pd.to_datetime(f.start)).dt.days; q=f[f.n.between(80,100)].copy(); q['fd']=pd.to_datetime(q.filed)
# year-ago comparative and current from the first 10-Q after the release
m=P[P.eps.notna()].merge(q,on='cik'); m=m[(m.e<m.d)&((m.d-m.e).dt.days<=75)&(m.fd>=m.d-pd.Timedelta(days=1))&((m.fd-m.d).dt.days<=60)]; k=['cik','date']; g=m.groupby(k).apply(lambda x:(abs(x.val-x.eps.iloc[0])<=.0051).any(),include_groups=False); print('press EPS vs 10-Q XBRL EPS of the quarter: n',len(g),'agree %.1f%%'%(100*g.mean()))
Z=pd.read_parquet(O+'/zip_earnings.parquet'); print('ZipLime earnings rows',len(Z),'years',pd.to_datetime(Z.announced_date_et).dt.year.value_counts().sort_index().to_dict()); print('sue present 2013-2020 %.1f%%'%(100*Z[pd.to_datetime(Z.announced_date_et)>='2013'].sue.notna().mean()),'median lag',Z.days_announcement_to_statement.median(),'share same day %.2f, >14d %.2f'%((Z.days_announcement_to_statement<=0).mean(),(Z.days_announcement_to_statement>14).mean()))

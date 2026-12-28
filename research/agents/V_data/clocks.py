"""Clock of acceptanceDateTime in the REAL submissions.zip (built 2026-12-26), from the lead's filings.parquet (all filings before 2021).
Own rule set: filingDate must equal acceptance ET date when accepted <=17:30, next business day after. Metadata only."""
import sys, pandas as pd, numpy as np
S=sys.argv[1]; F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet')
print(F.dtypes.to_string()); print(F.acceptanceDateTime.head(3).tolist()); print('null accept',F.acceptanceDateTime.isna().sum(), 'empty items 8-K', (F.form.str.startswith('8-K')&(F['items']=='')).sum())
F=F[F.filingDate>='2003-01-01'].copy()
t=pd.to_datetime(F.acceptanceDateTime.str[:19]); F['mid']=(t.dt.hour==0)&(t.dt.minute==0)&(t.dt.second==0); print('midnight placeholders 2003+',F.mid.sum()); 
fd=pd.to_datetime(F.filingDate)
et=t; u=t.dt.tz_localize('UTC').dt.tz_convert('America/New_York').dt.tz_localize(None); off=t-u; tw=u-off
F['last']=F.groupby('cik').filingDate.transform('max')
tick=C.set_index('cik').tickers.fillna('').str.replace('|','',regex=False).str.len()>0
F['has']=F.cik.map(tick)
for nm,x in(('ET',et),('UTC',u),('TWICE',tw)):
    h=x.dt.hour+x.dt.minute/60
    same=x.dt.normalize()==fd
    F['bad_'+nm]=(same!=(h<17.55))|(h<5.99)|(h>22.05)
    F['h_'+nm]=h
B=['bad_ET','bad_UTC','bad_TWICE']; G=F[~F.mid]
print('rows',len(G)); print('rule breaks, share of rows, all:',G[B].mean().round(4).to_dict())
G=G.assign(state=np.where(G.has,'has ticker now','ticker blank'))
print(G.groupby('state')[B].mean().round(4).assign(n=G.groupby('state').size()).to_string())
print(G.groupby(G.filingDate.str[:4])[B].mean().round(4).assign(n=G.groupby(G.filingDate.str[:4]).size()).to_string())
# per company best clock, >=8 rows
g=G.groupby('cik'); s=g[B].sum(); n=g.size(); s=s[n>=8]; mn=s.min(axis=1); w=(s.eq(mn,axis=0)); uniq=w.sum(axis=1)==1
best=w[uniq].idxmax(axis=1); st=g.state.first()
print('companies >=8 rows',len(s),'one clear clock',uniq.sum()); print(pd.crosstab(st.reindex(best.index),best).to_string())
lst=g['last'].first().reindex(best.index); print(pd.crosstab(np.where(lst>='2020-07-01','still filing H2 2020','last filing earlier'),best).to_string())

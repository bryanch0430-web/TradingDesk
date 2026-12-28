"""A1-04, A1-12, A1-14 on the full SEC population (lead's parquets from submissions.zip 2026-12-26)."""
import sys, pandas as pd, numpy as np
S=sys.argv[1]; F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet').set_index('cik')
has=C.tickers.fillna('').str.replace('|','',regex=False).str.len()>0
K=F[F.form=='8-K'].copy(); it=K['items'].str.split(',').map(lambda l:{x.strip() for x in l}); K['i12']=it.map(lambda s:'12' in s); K['i202']=it.map(lambda s:'2.02' in s)
a=K[K.i12]; print('Item 12 8-Ks',len(a),a.filingDate.min(),a.filingDate.max(),'companies',a.cik.nunique()); m=a.filingDate.str[:7].value_counts().sort_index(); print(m.to_dict())
print(a[a.filingDate<'2003-08-15'].filingDate.value_counts().sort_index().head(20).to_dict())
b=K[K.i202]; print('Item 2.02 8-Ks',len(b),b.filingDate.min(),'companies',b.cik.nunique()); print(b.groupby(b.filingDate.str[:4]).cik.agg(['size','nunique']).T.to_string())
last=b.groupby('cik').filingDate.max(); n=b.groupby('cik').size()
P=pd.DataFrame({'last':last,'n':n,'has':has.reindex(last.index)}); anyl=F.groupby('cik').filingDate.max().reindex(P.index); P['anylast']=anyl
for lab,q in(('all',P.index==P.index),('last 2.02 before 2020-07',P['last']<'2020-07-01'),('last ANY periodic/8-K before 2020-07',P.anylast<'2020-07-01'),('2.02 in H2 2020',P['last']>='2020-07-01')):
    print(lab,'companies',int(q.sum()),'with a current ticker',int(P[q].has.sum()),'%.2f%%'%(100*P[q].has.mean()))
for y in(2005,2008,2012,2016,2020):
    c=b[b.filingDate.str[:4]==str(y)].cik.unique(); print(y,'filers of 2.02 with a ticker now: %.1f%% of %d'%(100*has.reindex(c).mean(),len(c)))
z=b[(b.filingDate>='2010')&(b.filingDate<'2021')]; c=z.groupby(['cik',z.filingDate.str[:4]]).size(); print('company-years 2010-20',len(c),'exactly 4: %.1f fewer %.1f more %.1f'%(100*(c==4).mean(),100*(c<4).mean(),100*(c>4).mean()))
# interior years only (filed in year before and after) removes entry/exit years
ys=c.reset_index(name='k'); ys['y']=ys.filingDate.astype(int); idx=set(zip(ys.cik,ys.y)); inn=[((c_,y-1) in idx and (c_,y+1) in idx) for c_,y in zip(ys.cik,ys.y)]; q=ys[inn]; print('interior company-years',len(q),'exactly 4: %.1f fewer %.1f more %.1f'%(100*(q.k==4).mean(),100*(q.k<4).mean(),100*(q.k>4).mean()))
t=b[(b.cik==1318605)&(b.filingDate>='2020')]; print('Tesla 2020',t.filingDate.tolist()); ap=K[(K.cik==320193)&(K.filingDate>='2003')&(K.filingDate<'2005')]; print('Apple',ap[['filingDate','items']].values.tolist())

import sys, pandas as pd, numpy as np
S=sys.argv[1]; d=pd.read_parquet(S+'/facts.parquet',columns=['cik','tag','start','end','val','accn','form','filed']); print(len(d)); d=d[d.tag.isin(['epsd','ni'])]
d['days']=(pd.to_datetime(d.end)-pd.to_datetime(d.start)).dt.days; q=d[d.days.between(80,100)]
e=q[q.tag=='epsd']; first=e.sort_values('filed').drop_duplicates(['cik','end']); lat=e.sort_values('filed').drop_duplicates(['cik','end'],keep='last')
m=first.merge(lat,on=['cik','end'],suffixes=('','_l')); m=m[(m.val.abs()>=.05)]; r=(m.val_l/m.val); print('quarterly diluted EPS periods',len(m),'last filed value differs by factor >=1.4 or <=0.71: %.2f%%'%(100*((r>=1.4)|(r<=.71)).mean()),'any change %.1f%%'%(100*(m.val_l!=m.val).mean()))
# earliest filing by group
x=d[(d.tag=='epsd')].groupby('cik').filed.min(); print('companies with first EPS fact by year',x.str[:4].value_counts().sort_index().to_dict()); print('first by quarter end 2009-2011', x[x<'2012'].str[:7].value_counts().sort_index().to_dict())
# tagged Q4: companies filing 10-K; for each 10-K accession: is there an 80-100 day EPS ending on the annual period end?
k=d[(d.tag=='epsd')&d.form.isin(['10-K'])]; a=k[k.days.between(350,380)].groupby('accn').agg(end=('end','max'),cik=('cik','first'),filed=('filed','first')).reset_index()
qq=k[k.days.between(80,100)][['accn','end']].drop_duplicates().assign(hit=1); a=a.merge(qq,on=['accn','end'],how='left'); a['y']=a.filed.str[:4]; print('10-Ks with annual EPS',len(a),'with tagged Q4 EPS by filing year'); print((a.groupby('y').hit.apply(lambda s:s.notna().mean())*100).round(1).to_dict())
# usable same-accn pairs in 10-Q
t=q[(q.tag=='epsd')&(q.form=='10-Q')].copy(); t['ed']=pd.to_datetime(t.end); g=t.groupby('accn'); mx=g.ed.transform('max'); cur=t[t.ed==mx][['accn','cik','ed','filed']].drop_duplicates('accn'); pr=t.assign(gap=(mx-t.ed).dt.days); pr=pr[pr.gap.between(350,380)].accn.unique(); print('10-Qs with a current-quarter EPS',len(cur),'with the year-ago quarter in the same accn %.1f%%'%(100*cur.accn.isin(set(pr)).mean()))

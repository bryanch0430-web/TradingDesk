"""1) the 8 filers ZipLime leaves out (EDGAR test registrants?). 2) Is ZipLime's dated ticker the right company? Compare with the security NAME in the exchange directory of the day."""
import sys, re, json, io, pandas as pd, numpy as np
S,O,A3=sys.argv[1:4]; F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet').set_index('cik'); Z=pd.read_parquet(O+'/zip_announcements.parquet'); Z['cik']=Z.cik.astype(int)
b=set(zip(Z.cik,Z.accession_number)); K=F[F.form.isin(['8-K','8-K/A'])]; x=K[[t not in b for t in zip(K.cik,K.accessionNumber)]]
c=x.groupby('cik').size(); al=F[F.cik.isin(c.index)].groupby('cik').form.value_counts().unstack(fill_value=0); print(C.loc[c.index,['name','sic','tickers']].join(c.rename('missing_in_ZipLime')).join(al).to_string())
P=pd.read_parquet(O+'/events_joined.parquet')
stop=set('THE INC CORP CO LTD COMPANY CORPORATION INCORPORATED LIMITED PLC NEW COM HOLDINGS HOLDING GROUP DE COMMON STOCK TRUST OF AND'.split())
def w(s): return [t for t in re.sub(r'[^A-Z0-9 ]','',s.upper().replace('-',' ').replace('&',' ').replace('/',' ')).split() if t not in stop]
nm={}
for i,r in C.iterrows():
    L=[r['name']]+[f['name'] for f in json.loads(r.formerNames)]; nm[i]={t[0][:4] for t in map(w,L) if t}|{''.join(t)[:5] for t in map(w,L) if t}
def rd(f):
    t=[l for l in open(A3+'/wayback/'+f+'.txt',encoding='latin1').read().splitlines() if l.strip() and not l.startswith('File Creation')]
    d=pd.read_csv(io.StringIO('\n'.join(t)),sep='|',dtype=str,keep_default_na=False); d.columns=[q.strip() for q in d.columns]; s=d['Symbol'] if 'Symbol' in d else d['ACT Symbol']
    return dict(zip(s.str.strip().str.replace('.','',regex=False),d['Security Name'].str.strip()))
for day,fs in(('2005-06-05',['nasdaq_20050603','cqssym_20050608']),('2008-09-21',['nasdaqlisted_20080924','otherlisted_20080921']),('2011-11-15',['nasdaqlisted_20111109','otherlisted_20111124']),('2017-09-21',['nasdaqlisted_20170921','otherlisted_20170922'])):
    D={}; [D.update(rd(f)) for f in fs]; d0=pd.Timestamp(day); q=P[(P.d-d0).abs()<=pd.Timedelta(days=60)].sort_values('d').drop_duplicates('cik'); q=q[(q.zt!='')&(q.lastpricedate>=d0)&(q.firstpricedate<=d0)]
    t=q.zt.str.replace('.','',regex=False); inn=t.isin(D); q=q[inn]; t=t[inn]
    ok=[]
    for cik,s in zip(q.cik,t):
        k=w(D[s]); ok.append(bool(k) and (k[0][:4] in nm.get(cik,()) or ''.join(k)[:5] in nm.get(cik,())))
    q=q.assign(ok=ok,dn=[D[s] for s in t]); print(day,'ticker listed in that day\'s directory %.1f%%'%(100*inn.mean()),'n',len(q),'name agrees: dead %.1f%% alive %.1f%%'%(100*q[q.dead].ok.mean(),100*q[~q.dead].ok.mean()),'by confidence',q.groupby('ticker_confidence').ok.agg(['mean','size']).round(3).to_dict('index'))
    bad=q[~q.ok].sample(min(10,(~q.ok).sum()),random_state=3); print('   ',[(s,dn[:22],C.name.get(ci) if False else C.loc[ci,'name'][:22]) for s,dn,ci in zip(bad.zt,bad.dn,bad.cik)])

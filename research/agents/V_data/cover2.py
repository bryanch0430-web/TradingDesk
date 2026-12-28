"""A3-F1/F6/F7 with my own common-stock filter and my own copy of one directory. Dates and symbols only."""
import sys, io, re, pandas as pd, requests
A3=sys.argv[1]; W=A3+'/wayback/'
idx=[l.split() for l in open(W+'cdx_symdir.txt',encoding='utf8',errors='replace') if l.strip()]; print('cdx sample',idx[0])
def rd(txt):
    t=[l for l in txt.splitlines() if l.strip() and not l.startswith('File Creation')]; d=pd.read_csv(io.StringIO('\n'.join(t)),sep='|',dtype=str,keep_default_na=False); d.columns=[c.strip() for c in d.columns]; return d
f=lambda n:open(W+n+'.txt',encoding='latin1').read()
KEEP=re.compile(r'common|ordinary|class [a-c]\b|\binc\b|\bcorp|\bco\b|\bltd\b|\bcp\b|\bplc\b|bancorp|holding|group|compan',re.I); DROP=re.compile(r'warr|right|unit|pref|pfd|note|bond|deb|fund|trust|etf|etn|index|ishares|proshares|powershares|%|due|when|test|trups|corts|saturns|depositary|\bpr\b|\btr\b|\bfd\b|\bwt|\bwi\b|streettracks|holdrs|select sector|vanguard',re.I)
for ym,fs in(('2008-09',('nasdaqlisted_20080924','otherlisted_20080921')),('2013-10',('nasdaqlisted_20131031','otherlisted_20131023')),('2019-06',('nasdaqlisted_20190614','otherlisted_20190614')),('2005-06',('nasdaq_20050603','cqssym_20050608'))):
    T=set(pd.read_csv(f'{A3}/hf_ticks/tick_{ym}.csv',keep_default_na=False).ticker); T2=T|{x.replace('.','') for x in T}
    for x in fs:
        d=rd(f(x)); s=(d['Symbol'] if 'Symbol' in d else d['ACT Symbol']).str.strip(); n=d['Security Name']; k=n.str.contains(KEEP)&~n.str.contains(DROP)&s.str.match(r'^[A-Z.]+$'); 
        if 'Exchange' in d: k&=d.Exchange.str.strip().isin(['N','A','NYSE','AMEX','ASE'])
        q=s[k].drop_duplicates(); hit=q.str.replace('.','',regex=False).isin(T2); print(ym,x,'commons',len(q),'in HF %.1f%%'%(100*hit.mean()),'missing',list(q[~hit])[:8])
m=pd.read_csv(A3+'/vendor/shar_tickers_stocks.csv',dtype=str,keep_default_na=False); m=m[m.category.str.contains('Common Stock')]
for c in('firstpricedate','lastpricedate'): m[c]=pd.to_datetime(m[c])
m['base']=m.ticker.str.replace(r'\d+$','',regex=True); ti=pd.read_csv(A3+'/misc/tiingo_supported.zip',dtype=str,keep_default_na=False); ti=ti[ti.startDate!='']; wk=pd.read_csv(A3+'/misc/wiki_dates.csv',keep_default_na=False)
print('WIKI tickers',len(wk),'earliest last date',wk['last'].min(), 'max',wk['last'].max())
for y in(2004,2008,2012,2016,2020):
    d=pd.Timestamp(y,6,30); a=m[(m.firstpricedate<=d)&(m.lastpricedate>=d)]; dy=a[a.lastpricedate<=d+pd.DateOffset(years=1)]; dy=dy[dy.lastpricedate<'2021-01-01']; ds=str(d.date())
    tt=set(ti[(ti.startDate<=ds)&(ti.endDate>=ds)].ticker); ww=set(wk[(wk['first']<=ds)&(wk['last']>=ds)].ticker)
    print(y,'live',len(a),'not listed today %.0f%%'%(100*(a.isdelisted=='Y').mean()),'dying',len(dy),'Tiingo live %.0f dying %.1f | WIKI live %.0f dying %.1f'%(100*a.base.isin(tt).mean(),100*dy.base.isin(tt).mean(),100*a.base.isin(ww).mean(),100*dy.base.isin(ww).mean()))

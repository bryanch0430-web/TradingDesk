"""What are the remaining UTC rule breaks, and are the few odd-clock companies real? Item 2.02 8-Ks separately. Session mix. ET-read harm."""
import sys, pandas as pd, numpy as np
S=sys.argv[1]; F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet').set_index('cik')
F=F[F.filingDate>='2003-01-01'].copy(); t=pd.to_datetime(F.acceptanceDateTime.str[:19]); F=F[~((t.dt.hour==0)&(t.dt.minute==0)&(t.dt.second==0))]; t=t[F.index]
u=t.dt.tz_localize('UTC').dt.tz_convert('America/New_York').dt.tz_localize(None); tw=u-(t-u); fd=pd.to_datetime(F.filingDate)
F['u']=u; F['h']=u.dt.hour+u.dt.minute/60; F['lag']=(fd-u.dt.normalize()).dt.days
same=F.lag==0; F['bad']=(same!=(F.h<17.55))|(F.h<5.99)|(F.h>22.05)
ht=tw.dt.hour+tw.dt.minute/60; F['badT']=((tw.dt.normalize()==fd)!=(ht<17.55))|(ht<5.99)|(ht>22.05)
b=F[F.bad]; print('UTC breaks',len(b)); k=np.select([b.lag<0,(b.lag==0)&(b.h>=17.55)&(b.h<=22.05),(b.lag>0)&(b.h<17.55)&(b.h>=5.99),(b.h<5.99)|(b.h>22.05)],['filingDate BEFORE acceptance date','same day though after 17:33','dated later though before 17:33','outside 06-22'],'other')
print(pd.Series(k).value_counts().to_string()); print('lag days in breaks',b.lag.clip(-5,9).value_counts().sort_index().to_dict())
for y in('2013','2017','2019','2020'):
    x=b[b.filingDate.str[:4]==y]; print(y,'top filing dates of breaks',x.filingDate.value_counts().head(4).to_dict())
g=F.groupby('cik')[['bad','badT']].agg(['sum','size']); 
z=g[(g['bad']['size']>=8)&(g['badT']['sum']<g['bad']['sum'])]; print('companies better under TWICE',len(z),'of which bad share UTC >20%:',int((z['bad']['sum']/z['bad']['size']>.2).sum()))
q=z[z['bad']['sum']/z['bad']['size']>.2]; print(q.to_string()); print(C.loc[q.index,['name','tickers']].to_string())
E=F[F.form.isin(['8-K'])&(F.filingDate>='2004-08-23')&F['items'].str.contains('2.02',regex=False)]
print('Item 2.02 8-K rows',len(E),'companies',E.cik.nunique(),'UTC breaks %.3f%%'%(100*E.bad.mean()),'filingDate earlier than ET acceptance date:',int((E.lag<0).sum()))
e=E[~E.bad]; ses=np.select([e.h<9.5,e.h<16],['pre','day'],'post'); print((pd.crosstab(e.filingDate.str[:4],ses,normalize='index')*100).round(1).to_string())
print('gap filingDate minus ET acceptance date among 2.02:',E.lag.clip(-3,6).value_counts().sort_index().to_dict())
x=E[(E.filingDate>='2010')]; print('2010-2020 day-level: pre %.1f in-session %.1f 16-17:30 %.1f after 17:30 %.1f'%tuple(100*v for v in((x.h<9.5).mean(),((x.h>=9.5)&(x.h<16)).mean(),((x.h>=16)&(x.h<17.55)).mean(),(x.h>=17.55).mean())))

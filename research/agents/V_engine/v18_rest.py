"""Remaining checks: Wikipedia change dates (own parse), rename lists, B2 span list by start/stop, look-ahead scramble, whole-share loss on real prices, exits."""
from env import *
import re,csv,json,pickle,html,datetime as dt,strategies as s,rounds
X=W/'data/research/agents/B2_universe/ext';rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'))
L=list(csv.DictReader(open(X/'sp500_changes.csv',encoding='utf8')));log={}
for r in L:log.setdefault((r['action'],r['ticker'].replace('.','')),[]).append(r['date'])
h=(X/'wiki_sp500.html').read_text(encoding='utf8');best={}
for fn in('wiki_sp500.html','wiki_hist.html'):
    h=(X/fn).read_text(encoding='utf8');n=ok3=ex=0;miss=[]
    for tb in re.findall(r'<table.*?</table>',h,re.S):
        for tr in re.findall(r'<tr.*?</tr>',tb,re.S):
            c=[html.unescape(re.sub(r'<.*?>','',x)).strip() for x in re.findall(r'<t[dh].*?</t[dh]>',tr,re.S)]
            if len(c)<4:continue
            d=None
            for k in c[:1]:
                try:d=dt.datetime.strptime(re.sub(r'\[.*?\]','',k).strip(),'%B %d, %Y').date()
                except ValueError:pass
            if not d or not dt.date(2000,1,1)<=d<=dt.date(2020,12,31):continue
            for act,tk in(('add',c[1]),('remove',c[3] if len(c)>3 else '')):
                tk=tk.replace('.','').replace('-','')
                if not re.fullmatch(r'[A-Z]{1,5}',tk):continue
                n+=1;g=[abs((dt.date.fromisoformat(q)-d).days) for q in log.get((act,tk),[])];m=min(g) if g else 999;ok3+=m<=3;ex+=m==0
                if m>3:miss.append((act,tk,str(d),m))
    print(fn,'changes 2000-2020 parsed',n,'within 3 days',ok3,'exact',ex,'worst',miss[:6])
have={f.stem for f in (W/'data/research/sp/raw').glob('*.json')};import stocks
fw=0;mr=0;tot=0
for r in L:
    if r['action']=='remove' and r['reason']=='rename' and r['date']>='2000-01-01':
        tot+=1;a=[x for x in L if x['action']=='add' and x['ticker']==r['related'] and x['date']==r['date']]
        nm=a[0]['company'] if a else '';o=[x for x in rows if x[0]==r['ticker'] and x[3]==r['date']];nw=[x for x in rows if x[0]==r['related'] and x[2]==r['date']]
        if o and nw and o[0][1].split()[0].lower()!=nw[0][1].split()[0].lower():fw+=1;mr+=r['ticker'] in stocks.MAN
print('renames since 2000',tot,'| missed by the first-word rule',fw,'| of these in MAN',mr)
# look-ahead: scramble prices after a date, signals up to it must not move
import engine as E
def scr(P,x,seed=0):
    g=np.random.default_rng(seed);Q=dict(P)
    for k in('O','H','L','C','V','r','on','id','TR'):Q[k]=P[k].copy();Q[k][x:]=Q[k][x:]*np.exp(g.normal(0,.3,Q[k][x:].shape))+(0 if k not in('r','on','id') else g.normal(0,.05,Q[k][x:].shape))
    return Q
bad=[];n=0;orig=s.P_
for k,v in {**s.R1,**s.R2,**s.R3}.items():
    s.P_=orig;W0=v[1](*v[2][0])[1];cx=e.IX['2012-06-15'];s.P_=lambda key:scr(orig(key),cx+1);W1=v[1](*v[2][0])[1];s.P_=orig;n+=1
    a,b=W0[:cx+1],W1[:cx+1]
    if not np.array_equal(np.nan_to_num(a,nan=-7),np.nan_to_num(b,nan=-7)):bad.append(k)
    if np.array_equal(np.nan_to_num(W0,nan=-7),np.nan_to_num(W1,nan=-7)):print('  ',k,'does not react to later prices at all (calendar rule)')
print('look-ahead scramble at 2012-06-15: rules',n,'signals changed before it:',bad)
z=np.load(OUT/'panel.npz');A,M,S=z['A'],z['M'],list(z['S']);C=A[-1,:,3][M[-1]];sh=np.floor(1280/C)*C/1280;print('file prices on 2020-12-31 (after later splits): members above 1,280 USD',int((C>1280).sum()),'| average share of 1,280 that can be invested %.1f%%'%(100*sh.mean()))
for f,q in(('VTR','2015-08-18'),):pass
print('fetch_dev.py keeps only events before the cut; latest split in AMZN file:',max(dt.datetime.fromtimestamp(v['date'],dt.timezone.utc).date().isoformat() for v in json.loads((W/'data/research/sp/raw/AMZN.json').read_text())['chart']['result'][0]['events']['splits'].values()),'close',round(A[-1,S.index('AMZN'),3],3))

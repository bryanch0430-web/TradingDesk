"""(1) which names does round4.mon take among real ties at the 52-week high? (2) how many of the renames since 2000 can the first-word test judge?"""
from env import *
import csv,pickle,stocks
z=np.load(OUT/'panel.npz');stocks.B=OUT;P=stocks.load();c0=e.IX['2000-01-03']
for k in('O','H','L','C','V','r','on','id'):P[k][:c0]=np.nan
P['DV'][:c0]=0;P['r'][c0]=np.nan;tr=np.cumprod(1+np.nan_to_num(P['r']),0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr
import round4 as q
sc=np.where(q.M&~np.isnan(q.C),q.TR/q.rl(q.TR,252,'max'),np.nan);n=first=0;pos=[];same=0
for t in np.nonzero(e.MEND)[0]:
    if (~np.isnan(sc[t])).sum()<100:continue
    tie=np.nonzero(sc[t]>=1)[0]
    if len(tie)<=5:continue
    x=-np.where(np.isnan(sc[t]),-9e9,sc[t]);a=np.argsort(x)[:5];b=np.argsort(x,kind='stable')[:5];n+=1;first+=set(a)==set(tie[:5]);same+=set(a)==set(b);pos+=[np.searchsorted(tie,i)/(len(tie)-1) for i in a]
print('numpy',np.__version__,'| month-ends with more than 5 ties',n,'| default argsort takes exactly the 5 alphabetically first:',first,'| same set as a stable sort:',same,'| mean position of the chosen names inside the tie list (0 = first, 0.5 = no order) %.2f'%np.mean(pos))
import strategies as s,inspect;print([l.strip() for l in inspect.getsource(s).splitlines() if 'argsort' in l][:6])
x=np.zeros(300);print('B1 case, 300 equal scores, default argsort:',np.argsort(-x)[:5],'| 500 columns:',np.argsort(-np.zeros(500))[:5])
rows=pickle.load(open(OUT/'rows.pkl','rb'))[0];L=list(csv.DictReader(open(W/'data/research/agents/B2_universe/ext/sp500_changes.csv',encoding='utf8')));tot=both=0
for r in L:
    if r['action']=='remove' and r['reason']=='rename' and r['date']>='2000-01-01':
        tot+=1;both+=any(x[0]==r['ticker'] and x[3]==r['date'] for x in rows) and any(x[0]==r['related'] and x[2]==r['date'] for x in rows)
print('renames',tot,'with both rows found',both)

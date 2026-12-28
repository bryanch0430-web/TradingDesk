"""Round 4 rules S04, S05, S06 (price rules only; no earnings proxy) through the ORIGINAL round4 code on my panel. Prints daily statistics only, never the per-trade columns."""
from env import *
import json,stocks,time
stocks.B=OUT;P=stocks.load();c0=e.IX['2000-01-03']
for k in('O','H','L','C','V','r','on','id'):P[k][:c0]=np.nan
P['DV'][:c0]=0;P['r'][c0]=np.nan;P['on'][c0]=np.nan;tr=np.cumprod(1+np.nan_to_num(P['r']),0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr
import round4 as q
old={(x[0],tuple(x[2]),x[3],json.dumps(x[4]),x[5]):x[6] for x in json.load(open(W/'research/results/round4.json',encoding='utf8'))}
def show(lab,i,M=None):
    if M is not None:sv=q.M.copy();q.M[:]=M
    out=q.one((i,(),5,{}))
    if M is not None:q.M[:]=sv
    return {g:(round(z['cagr'],1),round(z['t'],2),round(z['ewt'],2)) for _,_,_,_,_,g,z in out}
for i in('S04','S05','S06'):print(i,'stored',{g:tuple(round(old[i,(),5,'{}',g][f],2) for f in('cagr','t','ewt')) for g in('DISC','VAL')},'| rerun',show(i,i))
S=P['syms'];M=q.M.copy();j=S.index('MNST');M2=M.copy();M2[(e.D>='2003-05-01')&(e.D<'2008-11-10'),j]=False;print('S04 without the wrong MNST span:',show('','S04',M2))
g=np.random.default_rng(1);t=time.time();v=[]
for _ in range(12):
    M3=M.copy();M3[:,g.choice(len(S),16,replace=False)]=False;v.append(show('','S05',M3)['VAL'])
print('S05 validation when 16 random names are dropped: CAGR range',min(x[0] for x in v),max(x[0] for x in v),'| t SPY range',min(x[1] for x in v),max(x[1] for x in v),'seconds %.0f'%(time.time()-t))

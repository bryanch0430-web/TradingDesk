"""Hand-calculated cases for the engine. Expected values are written out by hand, not taken from B1's ref.py."""
from env import *
import strategies as s
n=np.nan
def f(T,N,p=100.):return np.full((T,N),p),np.full((T,N),p)
usd=lambda r,cap:cap*(np.prod(1+r['net'])-1)
print('--- B1-02 hole in a held stock')
O,C=f(10,1);O[4]=C[4]=n;O[5:]=C[5:]=80;W_=np.full((10,1),n);W_[0]=1
P=panel(O,C);r=sim(P,W_,1280,mult=0);print('expected -256.00, engine %.2f; TR index last/first %.2f (true 0.80)'%(usd(r,1280),P['TR'][-1,0]/P['TR'][0,0]))
DV=np.zeros((10,1));O,C=f(10,1);O[4]=C[4]=n;DV[5]=5;P=panel(O,C,DV);print('5 USD dividend on first day back: expected +%.2f, engine %.2f'%(1280*.05*.7,usd(sim(P,W_,1280,mult=0),1280)))
DV=np.zeros((10,1));O,C=f(10,1);DV[5]=5;P=panel(O,C,DV);print('same dividend without the hole: engine %.2f'%usd(sim(P,W_,1280,mult=0),1280))
print('--- B1-03 last bar day 4, never priced again')
O,C=f(12,1);O[5:]=C[5:]=n
for lab,d in(('rule sells at close 8',8),('rule never sells',None)):
    W2=np.full((12,1),n);W2[0]=1
    if d:W2[d]=0
    r=sim(panel(O,C),W2,1280);print(lab,'| trades',[(int(a),int(b),round(float(x),5)) for a,b,_,x in r['trades']],'| last exposure %.2f | P&L %.2f'%(r['exp'][-1],usd(r,1280)))
print('--- B1-04 no bar on an order day')
O,C=f(12,2);O[5,0]=C[5,0]=n;O[6:,0]=C[6:,0]=60;W2=np.full((12,2),n);W2[0]=.5;W2[4]=.5
r=sim(panel(O,C),W2,2560,mult=0);print('keep both; stock 0 has no price on day 5, reopens 60. expected P&L -512, engine %.2f, trades %s'%(usd(r,2560),[(int(a),int(b),int(j),float(x)) for a,b,j,x in r['trades']]))
T=40;O,C=f(T,2);O[3,0]=C[3,0]=n;P=panel(O,C);en=np.zeros((T,2),bool);en[2,0]=en[8,1]=True;o=s.T;s.T=T;W2=s.slots(dict(C=C),en,np.zeros((T,2)),np.zeros((T,2),bool),5,20);s.T=o
print('slots: signal day 2, no bar day 3. planned entry 3; engine trades',[(int(a),int(b),int(j)) for a,b,j,_ in sim(P,W2,6400,mult=0)['trades']])
print('--- B1-05 band')
O,C=f(8,20);W2=np.full((8,20),n);W2[0]=.05;W2[3]=.01;print('cut 20 names 5%% -> 1%%: exposure after %.3f (asked 0.200)'%sim(panel(O,C),W2,25600)['exp'][5])
W2[3]=.05;O[2:,0]=C[2:,0]=195;r=sim(panel(O,C),W2,25600);print('one name +95%% (weight %.3f, target .05): turnover on rebalance day %.4f -> not trimmed'%(.05*1.95/(1+.05*.95),r['turn'][4]))
print('--- B1-06 fractions / B1-08 spread / B1-09 commission, one round trip at each price')
for p in(3.,10.,50.,700.,5000.):
    O,C=f(6,1,p);W2=np.full((6,1),n);W2[0]=1;W2[2]=0;r=sim(panel(O,C),W2,1280);print('price %7.2f: shares %.3f, round-trip cost %.4f USD (2x1.00 + 2x1280x4bp = %.4f)'%(p,1280/p,-usd(r,1280),2+2*1280*4e-4))
r=sim(panel(*f(6,1,50.)),W2,1280,plan='tiered');print('tiered round trip %.4f'%-usd(r,1280),'| half() of a stock:',e.half('AAPL')*1e4,'bp; tickers sharing an ETF symbol use the ETF figure: GLD',e.half('GLD')*1e4)
print('--- B1-10/B3-S5 boundary: entry inside VAL, exit after its end (synthetic dates)')
T=30;O,C=f(T,1);C[20:]=O[20:]=200;W2=np.full((T,1),n);W2[5]=1;W2[24]=0;P=panel(O,C);r=sim(P,W2,1280,mult=0)
old=(e.RF,e.SPY,e.YEARFRAC,e.MON);g=np.random.default_rng(0);e.RF=np.zeros(T);e.SPY=g.normal(0,.01,T);e.YEARFRAC=np.full(T,2020);e.MON=np.ones(T,int);r['net'][:15]+=1e-9*g.normal(size=15)
z=e.stats(r,np.arange(T)<15);print('segment = days 0-14; price doubles on day 20. trades counted %d, average %.1f%%, CAGR %.4f%%'%(z['ntr'],z['tr'],z['cagr']));e.RF,e.SPY,e.YEARFRAC,e.MON=old
print('--- B1-14 ties');T=6;en=np.zeros((T,300),bool);en[2]=True;o=s.T;s.T=T;W2=s.slots(dict(C=np.ones((T,300))),en,np.zeros((T,300)),np.zeros((T,300),bool),5,20);s.T=o;print('300 equal signals, 5 slots ->',np.nonzero(W2[2])[0].tolist())
print('--- B1-15 drawdown ignores first-day loss');e.RF,e.SPY=np.zeros(5),np.array([.01,-.01,.02,0,.01]);yy=(e.YEARFRAC,e.MON);e.YEARFRAC=np.full(5,2020);e.MON=np.ones(5,int);z=e.stats(dict(net=np.array([-.1,0,0,.001,0]),gross=np.array([-.1,0,0,.001,0]),turn=np.zeros(5),exp=np.ones(5),trades=[]),np.ones(5,bool));print('10%% loss on day one -> dd %.2f%%'%z['dd']);e.RF,e.SPY=old[:2];e.YEARFRAC,e.MON=yy
print('--- 2012 storm: sessions left counted on 2012-10-26:',s._n[e.IX['2012-10-26']],[d for d in e.DAYS if '2012-10-22'<=d<='2012-11-02'])

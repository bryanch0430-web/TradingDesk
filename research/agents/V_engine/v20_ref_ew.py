"""(1) edge cases of B1's replacement simulator ref.py; (2) equal-weight bias against RSP plus fee from two vendor pages (index-level figures up to 2020 only)."""
from env import *
sys.path.insert(0,str(W/'research/agents/B1_engine'));import ref,json
n=np.nan
def f(T,N,p=100.):return np.full((T,N),p),np.full((T,N),p),np.zeros((T,N))
O,C,D=f(14,2);O[4:8,0]=C[4:8,0]=n;Wt=np.full((14,2),n);Wt[0]=.5;Wt[3]=[0,.5];Wt[5]=.5
b=ref.run(O,C,D,Wt,ref.Cfg(cap=2560.,mult=0.));print('ref: sell order on day 4 (no price), changed to KEEP on day 6 (still no price), price back on day 8 -> trades',b['trades'],'exposure at the end %.2f (should stay 1.00)'%b['exp'][-1])
O,C,D=f(14,1);O[4:]=C[4:]=n;Wt=np.full((14,1),n);Wt[0]=1;b=ref.run(O,C,D,Wt,ref.Cfg(mult=0.,recover=0.));print('ref: single holding, recovery 0 -> net returns contain NaN:',bool(np.isnan(b['net']).any()),'equity end',b['eq'][-1])
O,C,D=f(14,1);D[4]=2.;O[4]=C[4]=n;Wt=np.full((14,1),n);Wt[0]=1;b=ref.run(O,C,D,Wt,ref.Cfg(mult=0.));print('ref: dividend dated on a missing day (as in September 2001) booked: %.2f, should be %.2f'%(b['eq'][-1]-1280,12.8*1.4))
O,C,D=f(14,1);O[4:]=C[4:]=n;Wt=np.full((14,1),n);Wt[0]=1
for rec in(1.,.7,0.):print('ref: recovery',rec,'P&L %.0f'%(ref.run(O,C,D,Wt,ref.Cfg(mult=0.,recover=rec))['eq'][-1]-1280),end=' | ')
print()
Y={int(k):v for k,v in json.load(open(OUT/'ew_years.json')).items()}
A=dict(zip(range(2004,2021),[16.48,7.41,15.46,.91,-40.06,44.61,21.37,-.66,17.16,35.54,14.06,-2.67,14.5,18.52,-7.84,28.91,12.66]))
B=dict(zip(range(2004,2021),[16.5,7.4,15.5,.9,-40.1,44.6,21.4,-.7,16.7,35.5,14.1,-2.7,14.5,18.5,-7.8,28.9,12.7]))
fee=lambda y:.40 if y<2017 else .30 if y==2017 else .20
ann=lambda v:100*(np.prod([1+x/100 for x in v])**(1/len(v))-1)
idx={y:((1+A[y]/100)*(1+fee(y)/100)-1)*100 for y in A};d0=1.651/np.prod([1+idx[y]/100 for y in range(2004,2010)]);r03=100*(d0**.25-1);print('index 2000-2003 implied by the 65.1%% decade figure: %.1f%% a year'%r03)
I=lambda a,b:ann(([r03]*4 if a==2000 else [])+[idx[y] for y in range(max(a,2004),b+1)])
for a,b in((2004,2014),(2000,2014),(2015,2020),(2004,2020)):
    c,l=ann([Y[y][0] for y in range(a,b+1)]),ann([Y[y][1] for y in range(a,b+1)]);print(a,b,'index %.1f | code EW %.1f gap %+.1f | like-for-like %.1f gap %+.1f'%(I(a,b),c,c-I(a,b),l,l-I(a,b)))
g=np.array([Y[y][1]-idx[y] for y in range(2004,2021)]);print('yearly like-for-like gaps 2004-2020: mean %+.2f, sd %.2f, t %.1f'%(g.mean(),g.std(ddof=1),g.mean()/g.std(ddof=1)*17**.5),'| 2015-2020 mean %+.2f sd %.2f'%(g[-6:].mean(),g[-6:].std(ddof=1)))
print('vendor pages differ by more than 0.1 in',[(y,A[y],B[y]) for y in A if abs(A[y]-B[y])>.1])

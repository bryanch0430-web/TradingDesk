import sys,math,statistics as st,random,sqlite3
# trade nets from pnl.py output (net USD, cost)
T=[('TNA','12-11',4463,-146.76),('FAZ','12-11',10179,437.63),('ERY','12-11',3182,29.5),('UPRO','12-11',3771,-63.88),('TMF','12-14',3826,-49.5),('FAZ','12-14',3165,55.27),('TZA','12-15',3791,159.38),('SPXU','12-15',3806,128.42),('FAZ','12-15',3177,44.54),('ERY','12-15',3831,-2.86),('TMF','12-15',3182,-38.82),('FAS','12-17',6291,218.21),('TMV','12-17',3197,15.45),('TMV','12-18',5124,-18.35)]
r=[n/c for _,_,c,n in T]; print('per-trade net mean %.2f%% sd %.2f%% t %.2f'%(100*st.mean(r),100*st.stdev(r),st.mean(r)/st.stdev(r)*len(r)**.5))
import collections
d=collections.defaultdict(float)
for _,k,_,n in T: d[k]+=n
v=list(d.values()); print('by entry day',dict(d),'t(5 days) %.2f'%(st.mean(v)/st.stdev(v)*len(v)**.5)); tot=sum(v)
print('total',tot,'without best trade',tot-437.63,'without best two',tot-437.63-218.21,'without best day',tot-max(v))
for m in(.25,.5,1.0): print(f'trades for t=2 / 80% power (2.8) / t=3 if true edge {m}% and sd {100*st.stdev(r):.1f}%:',[math.ceil((z*100*st.stdev(r)/m)**2) for z in(2,2.8,3)])
turn=2*sum(c for _,_,c,_ in T); print('turnover',turn,'each extra 10 bps per side costs',turn*.001,'commission bps round trip at avg notional',2/ (turn/28)*1e4)
print('avg size % NLV',100*turn/28/128000,'NLV effect of +0.5% net edge x 5 trades/wk x 52:',.005*turn/28*260/128000*100,'%/yr')

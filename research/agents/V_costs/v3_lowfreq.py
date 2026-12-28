"""Does a daily high/low/close spread estimate work for liquid stocks? Corwin-Schultz (2012) and Abdi-Ranaldo (2017), two-day corrected,
on development files only (to 2020-12-31). Compared with TAQ effective spreads by size quintile (Bogousslavsky & Collin-Dufresne 2019, Table 1).
Output = FULL spread in bps, average over stock-months. usage: v3_lowfreq.py sp_raw macro_raw"""
import json,pathlib,sys,datetime as dt
import numpy as np
sp,mac=map(pathlib.Path,sys.argv[1:3])
def bars(f):
    r=json.loads(f.read_text())['chart']['result'][0];q=r['indicators']['quote'][0]
    a=np.array([[t,*(q[k][i] if q[k][i] is not None else np.nan for k in('high','low','close','volume'))] for i,t in enumerate(r['timestamp'])],float)
    a=a[(a[:,1:4]>0).all(1)&(a[:,1]>=a[:,2])];ym=np.array([(dt.datetime(1970,1,1)+dt.timedelta(seconds=x-18000)).year for x in a[:,0]]);return a,ym
def est(a):
    H,L,C=np.log(a[:,1]),np.log(a[:,2]),np.log(a[:,3]);h0,l0,c0=H[:-1],L[:-1],C[:-1];h1,l1=H[1:].copy(),L[1:].copy()
    up=np.maximum(0,l1-c0);dn=np.maximum(0,c0-h1);h1=h1-up+dn;l1=l1-up+dn     # overnight adjustment
    b=(h0-l0)**2+(h1-l1)**2;g=(np.maximum(h0,h1)-np.minimum(l0,l1))**2;k=3-2*2**.5
    al=(np.sqrt(2*b)-np.sqrt(b))/k-np.sqrt(g/k);cs=np.maximum(0,2*(np.exp(al)-1)/(1+np.exp(al)))
    e0=(H[:-1]+L[:-1])/2;e1=(H[1:]+L[1:])/2;ar=np.sqrt(np.maximum(0,4*(c0-e0)*(c0-e1)))
    return cs*1e4,ar*1e4
def monthly(a,m):
    """negative two-day values are kept, the average over 21 days is set to zero if negative"""
    b=a[1:][m];out=[]
    for i in range(0,len(b)-20,21):
        x=b[i:i+21];H,L,C=np.log(x[:,1]),np.log(x[:,2]),np.log(x[:,3]);e0=(H[:-1]+L[:-1])/2;e1=(H[1:]+L[1:])/2
        out.append(np.sqrt(max(0,4*np.mean((C[:-1]-e0)*(C[:-1]-e1)))))
    return np.mean(out)*1e4
Y=(2006,2008,2012,2016,2019)
a,y=bars(mac/'SPY.json');cs,ar=est(a)
print('SPY  full spread by daily estimator, bps | a one-cent spread on the real price is under 1 bp')
for v in Y:
    m=y[1:]==v;print(v,f'Corwin-Schultz {cs[m].mean():.0f}  Abdi-Ranaldo {ar[m].mean():.0f}  AR monthly-corrected {monthly(a,m):.0f}  one cent = {100/np.median(a[1:][m,3]):.2f} bp')
o={v:[[],[],[],[]] for v in Y}
for f in sorted(sp.glob('*.json')):
    a,y=bars(f)
    if len(a)<300:continue
    cs,ar=est(a)
    for v in Y:
        m=y[1:]==v
        if m.sum()>200:
            o[v][3].append(monthly(a,m));o[v][0].append(cs[m].mean());o[v][1].append(ar[m].mean());o[v][2].append(np.nanmedian(a[1:][m,3]*a[1:][m,4]))
taq={2006:6.67,2008:8.29,2012:4.65,2016:4.77}
print('\nS&P 500 member files: mean full spread by daily estimator vs TAQ mean for the top size quintile; dollar volume of the median stock')
for v in Y:
    print(v,len(o[v][0]),f'CS {np.mean(o[v][0]):.0f}  AR {np.mean(o[v][1]):.0f}  AR monthly {np.mean(o[v][3]):.0f}  TAQ {taq.get(v,"-")}  share of stocks where CS half-spread > 10 bps: {np.mean(np.array(o[v][0])>20):.0%}  median ADV ${np.median(o[v][2])/1e6:.0f}M, 5th pct ${np.percentile(o[v][2],5)/1e6:.0f}M')

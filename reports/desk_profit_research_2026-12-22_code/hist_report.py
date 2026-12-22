import pickle,collections,statistics as st,pathlib,math
S=pathlib.Path(__file__).parent;R=pickle.load(open(S/'hist.pkl','rb'))
from hist_test import PAIR,SEG
def cl(L):  # [(date,ret)] -> mean of obs, date-clustered t
    n=len(L)
    if n<20: return n,float('nan'),float('nan')
    m=sum(r for _,r in L)/n; d=collections.defaultdict(float)
    for a,r in L: d[a]+=r-m
    se=math.sqrt(sum(v*v for v in d.values()))/n; return n,100*m,m/se
# baselines
print('BASELINE unconditional: next open->close | overnight close->open, %/day (date-clustered t)')
for seg in SEG:
    for nm,side in(('BULL funds 2-3x',1),('INVERSE funds',-1)):
        X=[r for r in R if r[0]==seg and PAIR[r[1]][1]==side and r[1] not in('GLD','SLV')]
        a=cl([(r[2],r[3]) for r in X]);b=cl([(r[2],r[4]) for r in X]);print(f"{seg} {nm:16s} n={a[0]:6d} intraday {a[1]:+.3f} t={a[2]:+.1f} | overnight {b[1]:+.3f} t={b[2]:+.1f}")
base={}
for r in R: base.setdefault((r[0],r[1]),[]).append((r[3],r[5]))
bm={k:(st.mean(x[0] for x in v),st.mean(x[1] for x in v if x[1] is not None)) for k,v in base.items()}
print('\nCODE: long the alerting fund at next open. excess = minus same fund average in that period')
codes=sorted({a for r in R for a in r[7]})
for hz,ix in(('same-day close',3),('3rd close',5)):
    print('\n--',hz); hits=[]
    for co in codes:
        row=[]
        for seg in SEG:
            L=[(r[2],r[ix]-bm[(seg,r[1])][0 if ix==3 else 1]) for r in R if r[0]==seg and co in r[7] and r[ix] is not None]
            row.append(cl(L))
        print(f"{co[0]:22s}{co[1]:8s}"+' | '.join(f"n={n:5d} {m:+.2f}% t={t:+.1f}" for n,m,t in row))
for want in('BULL','BEAR'):
    for seg in SEG:
        sg=1 if want=='BULL' else -1
        L=[(r[2],sg*(r[3]-bm[(seg,r[1])][0])) for r in R if r[0]==seg for a in r[7] if a[1]==want]
        print('ALL',want,'signed in alert direction, same-day',seg,'n=%d %+.3f%% t=%+.1f'%cl(L))
print('\nNOISE STOP: % of fund-days whose low is >= X% below the open (2020-2026)')
for s in PAIR:
    v=[r[6] for r in R if r[1]==s and r[0]!='2009-2019']; w=[r[6] for r in R if r[1]==s and r[0]=='2026']
    print(s,' '.join(f"{x}%:{100*sum(m<=-x/100 for m in v)/len(v):.0f}/{100*sum(m<=-x/100 for m in w)/len(w):.0f}" for x in(1.5,2.5,3.5,5)),end=' ; ')

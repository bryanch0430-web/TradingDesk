import pickle,pathlib,collections,math,random,statistics as st
S=pathlib.Path(__file__).parent;R=pickle.load(open(S/'hist.pkl','rb'))
from hist_test import PAIR,SEG
# one row per underlying-date-code (drop mirror duplicates): keep the 3x/2x BULL fund only, sign return by code bias
base=collections.defaultdict(list)
keep={'UPRO','SOXL','TECL','FAS','LABU','TNA','ERX','UGL','AGQ','TMF'}
for r in R:
    if r[1] in keep: base[(r[0],r[1])].append(r[3])
bm={k:st.mean(v) for k,v in base.items()}
def t(L):
    n=len(L);m=sum(x for _,x in L)/n;d=collections.defaultdict(float)
    for a,x in L:d[a]+=x-m
    return n,100*m,m/(math.sqrt(sum(v*v for v in d.values()))/n)
print('Bull funds only (one fund per underlying), directional alerts signed by label, minus fund mean; cost NOT deducted')
for seg in SEG:
    L=[(r[2],(1 if a[1]=='BULL' else -1)*(r[3]-bm[(seg,r[1])])) for r in R if r[0]==seg and r[1] in keep for a in r[7] if a[1]!='NEUTRAL']
    L2=[(r[2],(1 if a[1]=='BULL' else -1)*r[3]) for r in R if r[0]==seg and r[1] in keep for a in r[7] if a[1]!='NEUTRAL']
    print(seg,'excess n=%d %+.3f%% t=%+.1f'%t(L),'| raw n=%d %+.3f%% t=%+.1f'%t(L2))

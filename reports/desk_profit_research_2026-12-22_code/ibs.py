# IBS = (C-L)/(H-L). Fixed before running: buy < 0.2, exit > 0.8. Signal on day t bar; entry at NEXT OPEN. One bull fund per underlying.
import json,pathlib,math,collections,statistics as st
S=pathlib.Path(__file__).parent
SEG={'2009-2019':('design_hist','2000-01-01','2019-12-31'),'2020-2025':('sealed_hist','2020-01-01','2025-10-15'),'2026':('spent_290','2025-10-16','2026-12-31')}
EQ=['UPRO','SOXL','TECL','FAS','LABU','TNA','ERX'];OT=['UGL','AGQ','TMF'];INV=['SPXU','SOXS','TECS','FAZ','LABD','TZA','ERY']
def load(g,s): return [(b[0],*map(float,b[1:5])) for b in json.loads((S/'hist'/g/g/f'{s}.json').read_text())['bars']]
D={(k,s):load(v[0],s) for k,v in SEG.items() for s in EQ+OT+INV}
ibs=lambda b: None if b[2]<=b[3] else (b[4]-b[3])/(b[2]-b[3])
def cl(L):
    n=len(L)
    if n<20: return f'n={n:5d} (too few)'
    m=sum(r for _,r in L)/n;d=collections.defaultdict(float)
    for a,r in L:d[a]+=r-m
    return f"n={n:5d} {100*m:+.3f}% t={m/(math.sqrt(sum(v*v for v in d.values()))/n):+.1f}"
def rets(seg,syms,mode,lo_t,hi_t=.8,sign='low'):
    a,z=SEG[seg][1:];sig=[];base=[]
    for s in syms:
        b=D[(seg,s)];allr=[]
        rows=[]
        for i in range(1,len(b)-1):
            if not(a<=b[i][0] and b[i+1][0]<=z):continue
            r=b[i+1][4]/b[i+1][1]-1 if mode=='sameday' else b[i+1][1]/b[i][4]-1 if mode=='overnight' else b[i+1][4]/b[i][4]-1
            allr.append(r);x=ibs(b[i])
            if x is not None and (x<lo_t if sign=='low' else x>hi_t): rows.append((b[i+1][0],r))
        m=st.mean(allr);sig+=rows;base+=[(d,r-m) for d,r in rows]
    return sig,base
for nm,syms in(('EQUITY BULL 7 funds',EQ),('GOLD/SILVER/TREASURY bull',OT),('EQUITY INVERSE 7 funds',INV)):
    print('\n==',nm,'| gross return; [excess over same fund average]')
    for sign in('low','high'):
        for mode,lab in(('sameday','next open -> that close (tradable, desk clock)'),('c2c','SAME close -> next close (needs fill at signal close)'),('overnight','same close -> next open part')):
            for seg in SEG:
                a,b=rets(seg,syms,mode,.2,sign=sign); print(f"IBS {'<0.2' if sign=='low' else '>0.8'} {lab:55s}{seg:10s}{cl(a)}  [{cl(b)}]")
print('\nThreshold check, equity bull, next open -> close, gross')
for th in(.1,.15,.2,.25,.3): print(th,' | '.join(cl(rets(g,EQ,'sameday',th)[0]) for g in SEG))
print('\nCLASSIC hold: enter next open after IBS<0.2, exit next open after IBS>0.8. net of 7.5 / 15 bps a side')
def stats(r):
    e=pk=1;dd=0
    for x in r:e*=1+x;pk=max(pk,e);dd=min(dd,e/pk-1)
    sd=st.pstdev(r);return f"CAGR {100*(e**(252/len(r))-1):+6.1f}% Sharpe {st.mean(r)/sd*252**.5 if sd else 0:+.2f} DD {100*dd:4.0f}%"
def hold(b,a,z,c):
    pos=False;out=[];bh=[];tr=[];ent=0
    for i in range(1,len(b)):
        if not a<=b[i][0]<=z:continue
        x=ibs(b[i-1]);want=pos
        if x is not None: want=True if x<.2 else False if x>.8 else pos
        on=b[i][1]/b[i-1][4]-1 if pos else 0;idr=b[i][4]/b[i][1]-1 if want else 0
        r=(1+on)*(1+idr)-1
        if want!=pos:
            r-=c
            if want: ent=b[i][1]
            else: tr.append(b[i][1]/ent-1-2*c)
        pos=want;out.append(r);bh.append(b[i][4]/b[i-1][4]-1)
    return out,bh,tr
for seg in SEG:
    P=collections.defaultdict(dict);Q=collections.defaultdict(dict)
    for s in EQ+['UGL','TMF']:
        a,z=SEG[seg][1:];b=D[(seg,s)];o,bh,tr=hold(b,a,z,.00075);o2,_,_=hold(b,a,z,.0015)
        print(f"{seg} {s:5s} trades {len(tr):4d} win {100*sum(x>0 for x in tr)/len(tr):.0f}% avg {100*st.mean(tr):+.2f}% | {stats(o)} | 2x cost {stats(o2)} | hold {stats(bh)}")

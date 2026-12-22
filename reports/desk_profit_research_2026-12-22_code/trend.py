# Pre-stated: bull fund vs same fund only when its synthetic 1x index (fund return / leverage) closed above its 200d mean; act at NEXT OPEN; cost 10 bps per switch side (x2 shown). Cash earns 0.
import json,pathlib,math,statistics as st
S=pathlib.Path(__file__).parent
def load(g,s): return [(b[0],float(b[1]),float(b[4])) for b in json.loads((S/'hist'/g/g/f'{s}.json').read_text())['bars']]
def stats(r):
    e=1;pk=1;dd=0
    for x in r: e*=1+x;pk=max(pk,e);dd=min(dd,e/pk-1)
    sd=st.pstdev(r); return f"CAGR {100*(e**(252/len(r))-1):+6.1f}% vol {100*sd*252**.5:4.0f}% Sharpe {st.mean(r)/sd*252**.5 if sd else 0:+.2f} maxDD {100*dd:4.0f}%"
for g,lo,hi in(('design_hist','2009-01-01','2019-12-31'),('sealed_hist','2020-01-01','2025-10-15')):
    print('==',lo,hi)
    for s,L in(('UPRO',3),('SOXL',3),('TECL',3),('FAS',3),('TNA',3),('ERX',2),('LABU',3),('TMF',3)):
        b=load(g,s); idx=[1.0]
        for i in range(1,len(b)): idx.append(idx[-1]*(1+(b[i][2]/b[i-1][2]-1)/L))
        out={k:[] for k in('1x','hold','filt','filt2c','sameday','overnight')}
        for i in range(202,len(b)):
            if not lo<=b[i][0]<=hi: continue
            on=b[i][1]/b[i-1][2]-1; idr=b[i][2]/b[i][1]-1
            p1=idx[i-1]>sum(idx[i-200:i])/200; p2=idx[i-2]>sum(idx[i-201:i-1])/200
            gross=(1+(on if p2 else 0))*(1+(idr if p1 else 0))-1
            out['1x'].append(idx[i]/idx[i-1]-1); out['hold'].append(b[i][2]/b[i-1][2]-1)
            out['filt'].append(gross-.001*(p1!=p2)); out['filt2c'].append(gross-.002*(p1!=p2)); out['sameday'].append(idr-.002); out['overnight'].append(on-.002)
        print(s,len(out['1x']),'days'); 
        for k,v in out.items(): print('   ',f'{k:10s}',stats(v))

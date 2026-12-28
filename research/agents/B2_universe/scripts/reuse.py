"""Independent search for tickers whose price file belongs to another company than the index member. Uses replica's rows.json + change log."""
import json
from common import *
import entity as N, replica as R
L=json.load(open(OUT/'rows.json')); Z=np.load(OUT/'panel.npz'); S=list(Z['S']); M=Z['M']; A=Z['A']
DVOL=A[...,3]*A[...,4]
last={}   # last index row that carried each symbol
for r in ROWS:
    if r[0] not in last or r[2]>last[r[0]][2]: last[r[0]]=r
def addd(s,n): return (dt.date.fromisoformat(s)+dt.timedelta(days=n)).isoformat()
flags=[]; loaded={}
def F(s):
    if s not in loaded: loaded[s]=R.px(s)
    return loaded[s]
pct={}
for y in range(2000,2021):
    m=YR==y; dv=np.where(M[m],DVOL[m],np.nan)
    with np.errstate(all='ignore'): pct[y]=np.nanpercentile(dv,[1,2,5,50])
for l in L:
    if not l['bars']: continue
    k=(l['ticker'],l['start']); b=l['best']; f=F(b); fl=[]; r=N.iv[k]; reason=N.rem.get((l['ticker'],l['end']),{}).get('reason','') if l['end'] else 'member'
    fwd=[x[0] for x in N.forward(r)]; fin=N.forward(r)[-1]; finreason=N.rem.get((fin[0],fin[3]),{}).get('reason','') if fin[3] else 'member'
    s0=max(l['start'],'2000-01-01')
    if b not in fwd: fl.append(f'file {b} not in rename chain {">".join(fwd)}')
    own=last[b]
    if N.forward(own)[-1][:3]!=fin[:3]: fl.append(f'symbol later held by {own[1]} {own[2]}')
    if l['first']>addd(s0,10): fl.append(f'starts late {l["first"]} vs {s0}')
    if fin[3] and fin[3]<'2020-11-15' and finreason in('acquired','bankruptcy') and l['last']>addd(fin[3],45): fl.append(f'{finreason} {fin[3]} but bars to {l["last"]}')
    if l['end'] and reason=='rename' and b==l['ticker'] and l['last']>addd(l['end'],20) and l['end']<'2020-12': fl.append(f'renamed {l["end"]} but old symbol trades to {l["last"]}')
    idx=[i for i in range(T) if D[i]>=s0 and D[i]<(l['end'] or '9')]
    have=[i for i in idx if i in f]; g=max([b2-a-1 for a,b2 in zip(have,have[1:])] or [0])
    if g>3: fl.append(f'internal gap {g} sessions')
    if len(idx)-len(have)>10: fl.append(f'{len(idx)-len(have)} of {len(idx)} member days missing')
    dv=[f[i][3]*f[i][4] for i in have]; ys=[pct[int(D[i][:4])][1] for i in have]
    low=np.mean([v<p for v,p in zip(dv,ys)])
    if low>.5: fl.append(f'dollar volume below 2nd pct on {100*low:.0f}% of days, median ${np.median(dv)/1e6:.2f}M')
    if b in S:
        c=np.array([f[i][3] for i in have]); rr=np.abs(c[1:]/c[:-1]-1)
        if len(rr) and (rr>.8).any(): fl.append(f'{int((rr>.8).sum())} close-to-close moves >80%')
    if fl: flags.append(dict(ticker=l['ticker'],company=l['company'],start=l['start'],end=l['end'],best=b,used=l['used'],reason=reason,fin=finreason,days=l['days'],bars=l['bars'],medDV=float(np.median(dv)/1e6),flags=fl))
json.dump(flags,open(OUT/'reuse_flags.json','w'),indent=0)
for used in (True,False):
    print('=== used in panel:',used)
    for f in flags:
        if f['used']==used: print(f"{f['ticker']:6s}{f['company'][:28]:29s}{f['start']} {f['end'] or '-':11s}{f['best']:6s}{f['bars']}/{f['days']} dv{f['medDV']:.1f}M | "+' ; '.join(f['flags']))

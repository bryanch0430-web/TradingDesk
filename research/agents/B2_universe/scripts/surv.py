"""Effective coverage: for each member company and day, does the panel hold THAT company's prices? If not, why, and what became of the company."""
import json
from collections import Counter, defaultdict
from common import *
import entity as N, replica as R
L=json.load(open(OUT/'rows.json')); tk=set((SP/'tickers.txt').read_text().split()); files={p.stem for p in RAW.glob('*.json')}
ID=json.load(open(OUT/'ident.json')); Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; M=Z['M']
# own price file outside the rename chain (legal successor carries the history; evidence in REPORT.md section 3)
OWN={'ACE|2002-01-30':'CB','ACE|2010-07-15':'CB','TYC|1996-01-02':'JCI','TYC|2010-08-27':'JCI','CMB|1996-01-02':'JPM','PX|1996-01-02':'LIN','GPS|1996-01-02':'GAP','IR|1996-01-02':'TT','IR|2010-11-17':'TT','UA|2014-05-01':'UAA'}
YS=range(2000,2021); cause=defaultdict(lambda:np.zeros(T,int)); fate=defaultdict(lambda:np.zeros(T,int)); req=defaultdict(set); rows=[]; tot=np.zeros(T); good=np.zeros(T); owned=np.zeros_like(M)
NOT={('ASD','TT'),('TMPW','MNST')}   # rename link is right but the file under that symbol is another company
fixM=defaultdict(lambda:np.zeros(T,bool))
def bset(s):
    b=np.zeros(T,bool); k=R.px(s); b[list(k)]=True; return b
for l in L:
    key=f"{l['ticker']}|{l['start']}"; r=N.iv[(l['ticker'],l['start'])]; ch=N.forward(r); fin=ch[-1]; c=[x[0] for x in ch]
    mem=(D>=max(l['start'],'2000-01-01'))&(D<(l['end'] or '9')); tot+=mem
    if not mem.any(): continue
    cov=np.zeros(T,bool); disk=np.zeros(T,bool)
    for s in dict.fromkeys(c+([OWN[key]] if key in OWN else [])):
        if s not in files or s in R.REUSED or (l['ticker'],s) in NOT or key in ('GAP|1996-01-02','WEN|1996-01-02'): continue
        b=bset(s)&mem
        if s in S or True:
            w=ID['wrong'].get(key)
            if w and s==l['best']: b&=~((D>=w[0])&(D<w[1]))
        fixM[s]|=b&~disk; disk|=b
        if s in S: j=S.index(s); cov|=b&M[:,j]; owned[b&M[:,j],j]=True
    good+=cov; miss=mem&~cov
    if not miss.any(): continue
    fr=N.rem.get((fin[0],fin[3]),{}).get('reason','?') if fin[3] else 'member'; late=fin[3]>='2021'
    f={'acquired':'acquired','bankruptcy':'bankrupt','market cap':'dropped (size)','member':'still a member today','domicile':'moved abroad','spin-off':'other','rename':'merged into a renamed member','?':'other'}[fr]+(' 2021+' if late else ' by 2020' if fin[3] else '')
    nl=miss&disk; cause['right prices on disk, not linked']+=nl; rest=miss&~disk
    if rest.any():
        if any(x not in tk for x in c): ca='current symbol never requested'; req[c[-1]].add(l['ticker'])
        elif any(x in R.REUSED for x in c) or key in ('GAP|1996-01-02','WEN|1996-01-02'): ca='file is a reused ticker, excluded by hand list'
        elif ID['wrong'].get(key): ca='only a different company under the symbol'
        elif disk.any(): ca='file starts too late'
        else: ca='Yahoo returned nothing usable'
        cause[ca]+=rest
    else: ca='right prices on disk, not linked'
    fate[f]+=miss; rows.append((l['ticker'],l['company'],l['start'],l['end'],'>'.join(c),f,ca,int(miss.sum()),int(nl.sum())))
def tab(d,t):
    ks=sorted(d,key=lambda k:-d[k].sum()); print('---',t,'(average per day)'); print('year | '+' | '.join(ks))
    for y in YS: print(y,*[f'{d[k][YR==y].mean():6.1f}' for k in ks],'sum %.1f'%sum(d[k][YR==y].mean() for k in ks))
if __name__=='__main__':
    np.savez_compressed(OUT/'fixM.npz',S=sorted(fixM),M=np.stack([fixM[k] for k in sorted(fixM)],1)); print('repaired coverage %',[round(100*sum(v[YR==y].sum() for v in fixM.values())/tot[YR==y].sum(),1) for y in YS])
    print('year members  code coverage%  effective coverage%  panel names that are not members')
    for y in YS: m=YR==y; print(y,f"{tot[m].mean():.0f} {100*Z['cov'][m].sum()/tot[m].sum():.1f} {100*good[m].sum()/tot[m].sum():.1f} {(M&~owned)[m].sum(1).mean():.2f}")
    x=M&~owned; print('panel spans not owned by a member:',[(S[j],int(x[:,j].sum()),D[np.nonzero(x[:,j])[0][0]],D[np.nonzero(x[:,j])[0][-1]]) for j in range(len(S)) if x[:,j].any()])
    tab(cause,'uncovered members by technical cause'); tab(fate,'uncovered members by what became of the company')
    print('never requested:',{k:sorted(v) for k,v in req.items()})
    print('on disk but not linked:',[(q[0],q[2],q[3],q[4],q[8]) for q in rows if q[8]>1])
    json.dump(rows,open(OUT/'missing_rows.json','w'),indent=0)
    d=T-1; al=[l for l in L if not l['end'] or l['end']>D[d]]; m=[q for q in rows if not q[3] or q[3]>D[d]]
    y20=[q for q in m if True]; print('members on',D[d],len(al)); 
    last={}
    for l in al:
        q=next((q for q in m if q[0]==l['ticker'] and q[2]==l['start']),None)
        if q is None: continue
        r=N.iv[(l['ticker'],l['start'])]; cs=[x[0] for x in N.forward(r)]+[OWN.get(f"{l['ticker']}|{l['start']}",'')]
        if not any(s in S and M[d,S.index(s)] and d in R.px(s) for s in cs): last[l['ticker']]=(q[5],q[6])
    print('uncovered on the last day',len(last),Counter(last.values())); print({k:[t for t,v in last.items() if v==k] for k in set(last.values())})

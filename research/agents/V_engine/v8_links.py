"""Own rename chains from the change log; who is lost and why; B1's 16 tickers against B2's 17 symbols; effect of re-running fetch_stocks.py in this folder; CIK coverage of the price panel."""
from env import *
import csv,json,re,pickle,stocks,pyarrow.parquet as pq
from collections import Counter,defaultdict
rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'));SP=W/'data/research/sp'
have={f.stem for f in (SP/'raw').glob('*.json')};asked=set((SP/'tickers.txt').read_text().split());miss=json.loads((SP/'missing.json').read_text())
L=[r for r in csv.DictReader(open(W/'data/research/agents/B2_universe/ext/sp500_changes.csv',encoding='utf8'))]
ren={}
for r in L:
    if r['action']=='remove' and r['reason'] in('rename','domicile') and r['related']:ren[r['ticker'],r['date']]=r['related']
end={(r[0],r[2]):r[3] for r in rows};st=defaultdict(list);[st[r[0]].append(r) for r in rows]
def chain(r):
    out=[r[0]];t,z=r[0],r[3]
    while z and (t,z) in ren and len(out)<9:
        t=ren[t,z];out.append(t);n=[x for x in st[t] if x[2]==z];
        if not n:break
        z=n[0][3]
    return out
nd=lambda r,a='2000-01-01',b='2020-12-31':int(((e.D>=max(r[2],a))&(e.D<(r[3] or '9'))&(e.D<=b)).sum())
nr=[];ondisk=[]
for r,ch,n,s in lost:
    c=chain(r);m=[x for x in c+[stocks.MAN.get(c[-1],c[-1]),stocks.MAN.get(r[0],r[0])] ]
    tgt=c[-1] if c[-1]!=r[0] else stocks.MAN.get(r[0],r[0])
    if (r[0],r[3]) in ren or tgt!=r[0]:
        if tgt in have:ondisk.append((r[0],r[2],r[3],tgt,n))
        elif tgt not in asked:nr.append((r[0],r[2],r[3],tgt,n))
print('lost spans whose final symbol was never requested:',len(nr),'member-days',sum(x[4] for x in nr),'symbols',len({x[3] for x in nr}),sorted({x[3] for x in nr}))
for y in(2000,2020):print('  names a day',y,round(sum(((e.D>=max(x[1],'2000-01-01'))&(e.D<(x[2] or '9'))&(e.YEARFRAC==y)).sum() for x in nr)/(e.YEARFRAC==y).sum(),1))
print('lost spans whose final symbol is on disk:',len(ondisk),'member-days',sum(x[4] for x in ondisk));print('   ',sorted(ondisk,key=lambda x:-x[4])[:40])
b1='BBWI COR CPAY DAY DOC EG ELV FBIN GEN META MRSH PSKY RVTY WBD WTW XYZ'.split();b2='META ELV COR CPAY BBWI GEN DOC MRSH RVTY EG FBIN BALL BNY VMRK CTRA SW SKYD'.split()
print('B1 only',sorted(set(b1)-set(b2)),'B2 only',sorted(set(b2)-set(b1)),'both',len(set(b1)&set(b2)))
inv=defaultdict(list);[inv[v].append(k) for k,v in stocks.MAN.items()]
for t in sorted(set(b1)-set(b2)):print('  ',t,'replaces',inv[t],'member days up to 2020:',{k:sum(nd(r) for r in st[k]) for k in inv[t]})
print('B1 MAN list never requested recomputed:',sorted({v for v in stocks.MAN.values() if v not in asked}))
T={r[0] for r in rows};todo=[s for s in sorted(T) if s not in have and s not in miss]
print('fetch_stocks.py run in this folder: tickers it wants',len(T),'| skipped because a file exists',len(T&have),'| skipped as missing',len(T&set(miss)),'| would be downloaded with 2021+ data',len(todo))
print('codes in missing.json',Counter(map(str,miss.values())),'| code 400 examples',[k for k,v in miss.items() if v==400][:20])
cur=[r for r in rows if r[2]<='2020-12-31' and (r[3] or '9')>'2020-12-31'];us={(u[0][0],u[0][2]) for u in used};un=[r for r in cur if (r[0],r[2]) not in us];print('members on 2020-12-31',len(cur),'without prices',len(un),'of which left the index later (not counting renames)',sum(1 for r in un if r[3] and (r[0],r[3]) not in ren))
# exits
ex=[r for r in L if r['action']=='remove' and '2000-01-01'<=r['date']<='2020-12-31'];cv={(u[0][0],u[0][3]):u for u in used};cnt=Counter();c2=Counter();who=[]
for r in ex:
    cnt[r['reason']]+=1
    if (r['ticker'],r['date']) in cv:c2[r['reason']]+=1;who.append((r['reason'],r['ticker'],r['date']))
print('exits 2000-2020 by label:',dict(cnt),'| with prices:',dict(c2),'| acquired and covered',[x for x in who if x[0]=='acquired'])
# CIK gap
t=pq.read_table(W/'data/research/sec/companies.parquet',columns=['cik','name','tickers']).to_pylist();by={}
for c in t:
    for k in re.split(r'[,\s|;\[\]\'"]+',c['tickers'] or ''):
        if k:by.setdefault(k.replace('-','.'),c)
f=pq.read_table(W/'data/research/sec/filings.parquet',columns=['cik','form','filingDate']).to_pandas();f=f[f.form.isin(['10-Q','10-K','10-K405','10-KT'])];first=f.groupby('cik').filingDate.min()
gap=[]
for r,s,ch,h,n in used:
    c=by.get(s);a=max(r[2],'2004-09-01');z_=min(r[3] or '2020-12-31','2020-12-31')
    if a>=z_:continue
    if not c:gap.append((s,r[1],a,z_,'no SEC record',nd(r,a)));continue
    f0=first.get(c['cik'],'9');d=int(((e.D>=a)&(e.D<min(z_,f0))).sum())
    if d>70:gap.append((s,r[1],a,z_,f0,d))
print('used spans after 2004-09 where the first 10-Q/10-K under the CIK of the current ticker comes more than 70 sessions after the span starts:',len(gap),'member-days',sum(g[5] for g in gap),'of',sum(nd(u[0],'2004-09-01') for u in used));print('   ',sorted(gap,key=lambda g:-g[5]))

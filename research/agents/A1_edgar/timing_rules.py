"""How wrong is each naive clock, by whether the filer is still filing; how many 2.02 filings per year; lateness of a day-level rule. No prices."""
import csv,sys,collections
sys.path.insert(0,sys.argv[2]); from tz_rule import cand
R=[r for r in csv.DictReader(open(sys.argv[1],encoding='utf8'))]
g=collections.defaultdict(list)
for r in R: g[r['cik']].append(r)
h=lambda e:e.hour+e.minute/60
def bad(r,k):
    e=cand(r['acceptance'],k); x=h(e); return (not 6<=x<=22.05) or ((r['filing_date']==e.date().isoformat())!=(x<17.55))
C=collections.defaultdict(collections.Counter); late=collections.Counter()
for c,rows in g.items():
    if len(rows)<8: continue
    s={k:sum(bad(r,k) for r in rows) for k in(-1,0,1)}; o=sorted(s.values())
    if o[0]==o[1]: continue
    k=min(s,key=s.get); last=max(r['filing_date'] for r in rows); grp='dead (last 2.02 <=2020)' if last<'2021' else 'alive (2.02 filed in 2026)' if last>='2026' else 'middle'
    for r in rows:
        if bad(r,k): continue
        t=cand(r['acceptance'],k); q=C[grp]; q['n']+=1
        post=h(t)>=16; q['post']+=post
        for name,kk in(('UTC',0),('ET',-1)):
            e=cand(r['acceptance'],kk)
            if post and e.date()==t.date() and h(e)<16: q['post-close shown as before 16:00 same day, read as '+name]+=1
            if h(t)<9.5 and h(e)>=9.5: q['pre-open shown as after 09:30, read as '+name]+=1
        if '2010'<=r['filing_date'][:4]<='2020':
            late['n']+=1; late['pre-open: rule enters one session late']+=h(t)<9.5; late['after 17:30: rule enters one session late']+=h(t)>=17.55
            late['in session: enters next open']+=9.5<=h(t)<16; late['16:00-17:30: exact next open']+=16<=h(t)<17.55
for a in C: print(a,{k:(v if k=='n' else '%d (%.1f%% of n)'%(v,100*v/C[a]['n'])) for k,v in C[a].items()})
print('day-level rule 2010-2020',{k:(v if k=='n' else '%.1f%%'%(100*v/late['n'])) for k,v in late.items()})
yc=collections.Counter((r['cik'],r['filing_date'][:4]) for r in R if r['form']=='8-K' and '2010'<=r['filing_date'][:4]<='2020')
d=collections.Counter(min(v,9) for v in yc.values()); n=sum(d.values()); print('Item 2.02 8-Ks per CIK-year 2010-2020, n=%d'%n,{k:'%.1f%%'%(100*d[k]/n) for k in sorted(d)})

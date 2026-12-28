"""Item 2.02 coverage by company size, press-parse self-consistency, dead-company tickers, split trap. No prices."""
import csv,sys,collections,datetime as dt,io
X=sys.argv[1]; sys.path.insert(0,sys.argv[2])
Q=list(csv.DictReader(open(X+'/sample_quarters.csv',encoding='utf8')))
b=lambda r:'no revenue' if r=='' else '<10m' if float(r)<1e7 else '10-100m' if float(r)<1e8 else '100m-1bn' if float(r)<1e9 else '>=1bn'
t=collections.defaultdict(lambda:[0,0])
for q in Q:
    if q['source'] in('X','XD') and '2011'<=q['period_end'][:4]<='2020':
        k=(b(q['revenue'])); t[k][0]+=1; t[k][1]+=q['announce']!=''
print('XBRL company-quarters 2011-2020: share with an Item 2.02 8-K within 100 days after quarter end, by quarterly revenue')
for k in('no revenue','<10m','10-100m','100m-1bn','>=1bn'): print('  ',k,t[k][0],'%.1f%%'%(100*t[k][1]/max(1,t[k][0])))
g=collections.defaultdict(list)
for q in Q:
    if q['source']=='P' and q['announce']: g[q['cik']].append(q)
D=dt.date.fromisoformat; n=ok=0; big=0
for c,l in g.items():
    for a in l:
        if a['eps']=='': continue
        m=[z for z in l if 330<=(D(z['announce'])-D(a['announce'])).days<=400 and z['eps_prev']!='']
        if not m: continue
        n+=1; hit=any(abs(float(z['eps_prev'])-float(a['eps']))<=0.0051 for z in m); ok+=hit
print('press rows with a release about a year later:',n,'same EPS printed as prior-year figure: %.1f%%'%(100*ok/max(1,n)))
from mirror_sample import rng,lines,cik_slice
def samp(p,size,n,w):
    hdr=rng(p,0,300).decode('utf8','replace').split('\n')[0]; out=[]
    for i in range(n): out+=lines(rng(p,int((i+.3)*size/n),int((i+.3)*size/n)+w),False)
    return list(csv.DictReader(io.StringIO(hdr+'\n'+'\n'.join(out))))
E=samp('earnings_dates/entities.csv',1044810,4,50000); K=samp('earnings_dates/cik_tickers.csv',6120607,6,50000)
R=collections.defaultdict(str)
for r in csv.DictReader(open(X+'/sample_8k_202.csv',encoding='utf8')): R[r['cik']]=max(R[r['cik']],r['filing_date'])
print('entities sampled',len(E),'with a current ticker %.1f%%'%(100*sum(bool(e['tickers']) for e in E)/len(E)))
for lab,f in(('last 2.02 filing <=2020',lambda d:'2004'<d<'2021'),('2026',lambda d:d>'2026')):
    s=[e for e in E if f(R.get(e['cik'],''))]; print('  ',lab,len(s),'with ticker',sum(bool(e['tickers']) for e in s))
pc=collections.defaultdict(int)
for k in K: pc[k['cik']]=max(pc[k['cik']],k['ticker']!='')
print('press-release ticker table: rows',len(K),'CIKs',len(pc),'with at least one ticker found %.1f%%'%(100*sum(pc.values())/len(pc)))
for l in cik_slice('fundamentals/quarters.csv',33977316,1141391):
    if '2013-03'<l.split(',')[1]<'2015-04': print('MA',l)

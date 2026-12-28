"""Cross-check the GitHub mirror (bulk zip of 2026-11-08) with older EDGAR JSON snapshots, and profile the EPS tables. No prices."""
import json,csv,sys,collections,datetime as dt
X,S=sys.argv[1:3]
c=json.load(open(X+'/cik_check.json'))
def snap(files):
    o={}
    for f in files:
        d=json.load(open(S+'/'+f,encoding='utf8')); r=d['filings']['recent'] if 'filings' in d else d
        for i in range(len(r['form'])):
            if r['form'][i] in('8-K','8-K/A') and '2.02' in r['items'][i].split(','): o[r['accessionNumber'][i]]=(r['filingDate'][i],r['acceptanceDateTime'][i][:19])
    return o
for cik,fs in(('320193',['aapl.json','aapl001.json']),('1318605',['sub_fixture.json'])):
    s=snap(fs); m={x.split(',')[4].strip():(x.split(',')[1],x.split(',')[2]) for x in c[cik]}
    lo,hi=min(v[0] for v in s.values()),max(v[0] for v in s.values())
    ov={a for a,v in m.items() if lo<=v[0]<=hi}
    dif=collections.Counter()
    for a in set(s)&set(m):
        h=(dt.datetime.fromisoformat(m[a][1])-dt.datetime.fromisoformat(s[a][1])).total_seconds()/3600; dif[h]+=1
    print(cik,'snapshot',lo,hi,'n=',len(s),'mirror in range',len(ov),'missing in mirror',len(set(s)-set(m)),'extra',len(ov-set(s)),'hour shift 2026-11 vs older snapshot',dict(dif))
Q=list(csv.DictReader(open(X+'/sample_quarters.csv',encoding='utf8')))
print('quarters sample',len(Q),'source',collections.Counter(q['source'] for q in Q))
y=collections.defaultdict(collections.Counter)
for q in Q:
    k=(q['announce'] or q['available'])[:4]; y[k]['n']+=1; y[k]['eps']+=q['eps']!=''; y[k]['both']+=(q['eps']!='' and q['eps_prev']!=''); y[k]['src_'+q['source']]+=1; y[k]['noperiod']+=q['period_end']==''; y[k]['no_announce']+=q['announce']==''
for k in sorted(y): print(k,dict(y[k]))
R=list(csv.DictReader(open(X+'/sample_press_release_2004_2011.csv',encoding='utf8')))
y=collections.defaultdict(collections.Counter)
for r in R: k=r['date'][:4]; y[k]['n']+=1; y[k]['eps']+=r['eps']!=''; y[k]['both']+=r['eps']!='' and r['eps_prev']!=''; y[k]['rev']+=r['revenue']!=''
print('press releases'); 
for k in sorted(y): print(k,dict(y[k]),'EPS+prior %.0f%%'%(100*y[k]['both']/y[k]['n']))
